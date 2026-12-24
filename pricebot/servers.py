"""The free servers the bot can live on: which of them answers Telegram, and how the copies stay one bot.

SERVERS lists their addresses, best first. Telegram sends every message to one address (the webhook). Whoever is
awake looks after it: the laptop every minute, the server itself, or a GitHub run every half hour. The first server in
the list that says it is well gets the messages; when it goes quiet they move to the next one, and back when it
returns. With no server left, the laptop (or a GitHub run) asks Telegram itself, as before.

The copies share what they know through the servers (POST /sync): a small database holding only what changed, gzipped
and encrypted with a key made from the bot token, merged on the other side by the same rules as the shared copy on
GitHub (see sync.py), and answered with what changed there. So a price the laptop read at home is on the server a few
minutes later, and a watch somebody added on the server is on the laptop.

Nothing here needs an account or a password of its own: every secret is worked out from the bot token.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import hmac
import json
import logging
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

log = logging.getLogger("pricebot.servers")

ALLOWED_UPDATES = ["message", "callback_query", "inline_query"]
MARGIN = 20 * 60           # rows this much older than the last exchange go again: a crawl was under way then
FRESH_S = 20 * 60          # the laptop counts as on for this long after it last spoke to a server
SEAL_TTL = 15 * 60         # a sealed message older than this is refused
FIRST_TIME = 7 * 86400     # two copies that never spoke: the products seen in these days (older ones are hardly on sale)
MAX_BODY = 60 * 1024 * 1024
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


# ---------- who is there ----------
_env_seen: tuple[float, str] = (0.0, "")


def listed() -> list[str]:
    """The servers' addresses, best first. The deploy script writes SERVERS into .env while the bot is running, so
    the file is read again whenever it changes."""
    global _env_seen
    value = os.getenv("SERVERS", "")
    if not value and os.getenv("SERVERS_FROM_ENV_FILE", "1") == "1":
        try:
            changed = _ENV_FILE.stat().st_mtime
            if changed != _env_seen[0]:
                line = next((x for x in _ENV_FILE.read_text(encoding="utf-8").splitlines()
                             if x.strip().startswith("SERVERS=")), "SERVERS=")
                _env_seen = (changed, line.split("=", 1)[1].strip().strip('"').strip("'"))
            value = _env_seen[1]
        except OSError:
            pass
    return [u.strip().rstrip("/") for u in value.split(",") if u.strip().startswith(("https://", "http://"))]


def host(base: str) -> str:
    return urlsplit(base).netloc


def label(base: str) -> str:
    """How the logs call a server: GitHub's are public, and an address there invites strangers."""
    urls = listed()
    return f"server {urls.index(base) + 1}" if base in urls else "a server"


# ---------- secrets, all from the bot token ----------
def secret(label: str) -> str:
    return hmac.new(os.getenv("BOT_TOKEN", "").encode(), f"pricebot:{label}".encode(), hashlib.sha256).hexdigest()


def hook_path() -> str:
    """Where Telegram delivers: nobody can guess it, and every delivery carries hook_secret() as well."""
    return "/tg/" + secret("hook path")[:32]


def hook_secret() -> str:
    return secret("hook header")


def _fernet():
    import base64
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(bytes.fromhex(secret("sync key"))))


def seal(raw: bytes) -> bytes:
    return _fernet().encrypt(raw)


def unseal(blob: bytes) -> bytes:
    """Raises cryptography's InvalidToken for anything not sealed with our key in the last few minutes."""
    return _fernet().decrypt(blob, ttl=SEAL_TTL)


def pass_note(now: float | None = None) -> str:
    """Goes with every request between copies (X-Link), so a server refuses a stranger's before reading it."""
    at = str(int(now or time.time()))
    return f"{at}.{secret('link ' + at)}"


def pass_ok(note: str) -> bool:
    at, _, mark = (note or "").partition(".")
    return at.isdigit() and abs(time.time() - int(at)) < SEAL_TTL and hmac.compare_digest(mark, secret("link " + at))


def pack(path: str) -> bytes:
    """A database file -> gzip -> sealed. Read in steps: the whole file is never in memory."""
    import io
    out = io.BytesIO()
    with open(path, "rb") as f, gzip.GzipFile(fileobj=out, mode="wb", compresslevel=6) as z:
        while part := f.read(1 << 20):
            z.write(part)
    return seal(out.getvalue())


def unpack(blob: bytes, folder: str) -> str:
    """Back to a database file (its path; the caller deletes it)."""
    import io
    raw = unseal(blob)
    fd, path = tempfile.mkstemp(suffix=".db", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f, gzip.GzipFile(fileobj=io.BytesIO(raw)) as z:
            while part := z.read(1 << 20):
                f.write(part)
    except BaseException:
        os.remove(path)
        raise
    return path


# ---------- what changed here, for the other side ----------
STATE = ("users", "watches", "keywords", "model_watches", "tombstones")     # small: always sent whole
META = ("key IN ('digest_day', 'weekly_week', 'last_run') OR key LIKE 'crawled:%' OR key LIKE 'inst:%' "
        "OR key LIKE 'q:%' OR key LIKE 'launch:%' OR key LIKE 'mtgt:%'")


def temp_folder(db) -> str:
    if os.getenv("WORK_DIR"):                       # a server's disk is small: its scratch space is elsewhere
        os.makedirs(os.environ["WORK_DIR"], exist_ok=True)
        return os.environ["WORK_DIR"]
    path = getattr(db, "path", "") or ""
    if not path or path.startswith((":memory:", "file:")):
        return tempfile.gettempdir()
    folder = os.path.join(os.path.dirname(os.path.abspath(path)), "tmp")
    os.makedirs(folder, exist_ok=True)
    return folder


class _Side:
    """The bot's database on a connection of its own, so a long copy or merge never keeps the bot waiting."""

    def __init__(self, db):
        self.path = db.path
        self.shared = not db.path or db.path.startswith((":memory:", "file::memory:"))
        self.con = db.con if self.shared else sqlite3.connect(db.path, timeout=60, check_same_thread=False)

    def close(self) -> None:
        if not self.shared:
            self.con.close()


def delta(db, since: float, rows: bool = True, note: dict | None = None) -> str:
    """What the other side hasn't seen, as a small database file of the same shape. rows=False: only the people's
    side of it (settings, watches), a few KB. note: kept in the file's meta as link:<name>."""
    from .db import DB
    fd, path = tempfile.mkstemp(suffix=".db", dir=temp_folder(db))
    os.close(fd)
    DB(path, wal=False, scratch=True).con.close()
    side = _Side(db)
    con = side.con
    cols = lambda t: ", ".join(r[1] for r in con.execute(f"PRAGMA table_info({t})").fetchall())
    try:
        con.commit()
        con.execute("ATTACH DATABASE ? AS d", (path,))
        con.execute("PRAGMA d.synchronous=OFF")          # a file we send and delete: nothing to keep through a crash
        con.execute("PRAGMA d.journal_mode=MEMORY")
        try:
            for t in STATE:
                con.execute(f"INSERT OR REPLACE INTO d.{t}({cols(t)}) SELECT {cols(t)} FROM main.{t}")
            if rows:
                since = int(max(0, since))
                con.execute(f"INSERT INTO d.products({cols('products')}) SELECT {cols('products')} FROM main.products "
                            "WHERE last_seen >= ? OR oos_at >= ?", (since, since))
                con.execute("INSERT INTO d.prices(key, price, ts) SELECT key, price, ts FROM main.prices WHERE ts >= ?",
                            (since,))
                con.execute("INSERT INTO d.alerts(chat_id, key, price, ts) SELECT chat_id, key, price, ts "
                            "FROM main.alerts WHERE ts >= ?", (since,))
                con.execute("INSERT OR REPLACE INTO d.codes SELECT * FROM main.codes")
            con.execute(f"INSERT OR REPLACE INTO d.meta(key, value) SELECT key, value FROM main.meta WHERE {META}")
            for k, v in (note or {}).items():
                con.execute("INSERT OR REPLACE INTO d.meta(key, value) VALUES(?, ?)", (f"link:{k}", str(v)))
            con.commit()
        finally:
            con.commit()
            con.execute("DETACH DATABASE d")
    except BaseException:
        os.remove(path)
        raise
    finally:
        side.close()
    return path


def lists_note(db) -> dict:
    """The finished /top, /week... lists travel with the prices: the server needn't work them out again."""
    import base64
    from .worker import lists_file
    try:
        path = lists_file(db.path)
        if time.time() - path.stat().st_mtime < 3 * 3600:
            return {"lists": base64.b64encode(path.read_bytes()).decode()}
    except (OSError, TypeError):
        pass
    return {}


def notes(path: str) -> dict:
    con = sqlite3.connect(path)
    try:
        return {k[5:]: v for k, v in con.execute("SELECT key, value FROM meta WHERE key LIKE 'link:%'")}
    finally:
        con.close()


def take_in(db, path: str) -> dict:
    """Merge the other side's file into ours. Returns its notes."""
    from .sync import merge_into
    note = notes(path)
    side = _Side(db)
    try:
        merge_into(side, path)
        newer = _newer_run(side.con, path)
        if newer:
            side.con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('last_run', ?)", (newer,))
            side.con.commit()
    finally:
        side.close()
    return note


def _newer_run(con, path: str) -> str | None:
    """The other side's last crawl, when it ended after ours (/status shows it)."""
    other = sqlite3.connect(path)
    try:
        at = lambda c: (c.execute("SELECT value FROM meta WHERE key='last_run'").fetchone() or [None])[0]
        theirs, ours = at(other), at(con)
        when = lambda v: float(json.loads(v).get("at", 0)) if v else 0.0
        return theirs if when(theirs) > when(ours) else None
    except (ValueError, AttributeError):
        return None
    finally:
        other.close()


# ---------- asking a server ----------
def client(timeout: float = 20) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers={"User-Agent": "PriceBotEG-link/1.0"})


async def health(base: str, timeout: float = 20, http: httpx.AsyncClient | None = None) -> dict | None:
    """What the server says about itself, or None when it doesn't answer like one of ours."""
    own = http is None
    http = http or client(timeout)
    try:
        r = await http.get(base + "/health", timeout=timeout)
        data = r.json() if r.status_code == 200 else None
        return data if isinstance(data, dict) and data.get("bot") == secret("who")[:12] else None
    except Exception as e:
        log.info("servers: %s doesn't answer (%s)", label(base), type(e).__name__)
        return None
    finally:
        if own:
            await http.aclose()


def well(h: dict | None) -> bool:
    return bool(h and h.get("ready") and not h.get("resting"))


async def exchange(db, base: str, who: str, rows: bool = True, h: dict | None = None) -> bool:
    """Send this server what changed here, take what changed there."""
    h = h or await health(base)
    if not h or not h.get("ready"):
        return False
    at = time.time()
    since = float((h.get("linked") or {}).get(who, 0)) or at - FIRST_TIME
    got = f"got:{host(base)}"
    want = float(db.meta_get(got, "0") or 0) or max(at - FIRST_TIME, float(db.meta_get("merged_remote_at", "0") or 0) - 7200)
    note = {"from": who, "at": at, "rows": int(rows), "since": want}
    if rows:
        note |= lists_note(db)
    path = await asyncio.to_thread(delta, db, since - MARGIN, rows, note)
    try:
        body = await asyncio.to_thread(pack, path)
    finally:
        os.remove(path)
    async with client(280 if rows else 40) as http:
        r = await http.post(base + "/sync", content=body,
                            headers={"Content-Type": "application/octet-stream", "X-Link": pass_note()})
    if r.status_code != 200:
        log.warning("servers: %s refused the exchange (%s)", label(base), r.status_code)
        return False
    back = await asyncio.to_thread(unpack, r.content, temp_folder(db))
    try:
        note = await asyncio.to_thread(take_in, db, back)
    finally:
        os.remove(back)
    if rows and note.get("rows") == "1":
        db.meta_set(got, note.get("at", 0))
    if rows:
        log.info("servers: exchanged with %s: sent %.1f MB, got %.1f MB in %.0f s", label(base), len(body) / 1e6,
                 len(r.content) / 1e6, time.time() - at)
    return True


async def boot(base: str) -> bool:
    """A backup server with an empty disk: tell it to fetch the shared copy from GitHub (it takes about a minute)."""
    async with client(290) as http:
        r = await http.post(base + "/boot", content=seal(b"boot"), headers={"X-Link": pass_note()})
    log.info("servers: %s started from the shared copy: %s", label(base), "ok" if r.status_code == 200 else r.status_code)
    return r.status_code == 200


async def exchange_all(db, who: str, rows: bool = True) -> int:
    done = 0
    for base in listed():
        try:
            h = await health(base)
            if h and h.get("empty") and rows and await boot(base):
                h = await health(base)
            done += await exchange(db, base, who, rows, h) if h else 0
        except Exception as e:
            log.warning("servers: exchange with %s failed: %s: %s", label(base), type(e).__name__, str(e)[:120])
    return done


# ---------- who answers Telegram ----------
class Referee:
    """Keeps Telegram's webhook on the first server that is well.

    look() -> the health of the server that has the messages, or None when no server can take them (the caller may
    then ask Telegram itself). `patience`: how many looks in a row a server may miss before its messages move on."""

    def __init__(self, tg, patience: int = 3):
        self.tg, self.patience = tg, patience
        self.missed: dict[str, int] = {}
        self.active: str | None = None
        self.health: dict = {}

    @property
    def main(self) -> bool:
        """The active server does everything (crawls, alerts, evening summary), not just the answering."""
        return self.active is not None and self.health.get("role") == "main"

    async def look(self, tries: int = 1, pause: float = 12) -> dict | None:
        urls = listed()
        if not urls:
            self.active, self.health = None, {}
            return None
        info = await self.tg.get_webhook_info()
        now_at = next((b for b in urls if info.url and info.url.startswith(b + "/")), None)
        for base in urls:
            h, fine = None, False
            for n in range(tries):
                if n:
                    await asyncio.sleep(pause)          # asleep: the first request woke it up
                    info = await self.tg.get_webhook_info() if base == now_at else info
                h = await health(base)
                fine = well(h) and not (base == now_at and self._stuck(info))
                if fine or (h and h.get("resting")):    # it says itself that it stopped: no use asking again
                    break
            if fine:
                self.missed[base] = 0
                if base != now_at:
                    await self.point(base)
                self.active, self.health = base, h
                return h
            self.missed[base] = self.missed.get(base, 0) + 1
            if base == now_at and self.missed[base] < self.patience and not (h and h.get("resting")):
                self.active = base                       # a hiccup: its messages wait at Telegram meanwhile
                self.health = self.health or h or {"role": "main"}
                return self.health
        if self.active or now_at:
            log.warning("servers: none of them answers")
        self.active, self.health = None, {}
        return None

    @staticmethod
    def _stuck(info) -> bool:
        """Telegram has had messages it couldn't deliver for a while, whatever the server says about itself."""
        err = getattr(info, "last_error_date", None)
        err = err.timestamp() if hasattr(err, "timestamp") else float(err or 0)
        return bool((info.pending_update_count or 0) > 0 and err and time.time() - err < 180)

    async def point(self, base: str) -> None:
        await self.tg.set_webhook(url=base + hook_path(), secret_token=hook_secret(), max_connections=10,
                                  allowed_updates=ALLOWED_UPDATES, drop_pending_updates=False)
        log.info("servers: Telegram's messages now go to %s", label(base))

    async def release(self) -> None:
        """Before asking Telegram ourselves (getUpdates): a webhook left behind makes it refuse."""
        info = await self.tg.get_webhook_info()
        if info.url:
            await self.tg.delete_webhook(drop_pending_updates=False)
            log.info("servers: no server answers, Telegram's messages come here")
