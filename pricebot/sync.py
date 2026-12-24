"""One shared database for the laptop copy and the cloud copy.

The repository is public, so the shared file is encrypted with a key derived from
BOT_TOKEN (a GitHub secret and in the laptop's .env): nobody else can read it.

Both copies keep their own SQLite file and, around every run, exchange it through
the repository's `data` branch (a single commit holding pricebot.db.gz, replaced
each time). Nothing is overwritten blindly: the other side's file is *merged* in.
- products: the row seen most recently wins
- price history, alerts, codes: union
- users, watches, keywords: union, minus what was deleted on either side (tombstones)

So the laptop can be closed for a day: the cloud keeps the history going, and when
the laptop is back it merges the cloud's day before saving its own work.
"""
from __future__ import annotations

import gzip
import io
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

log = logging.getLogger(__name__)
BRANCH = "data"
DATA_FILE = "pricebot.db.enc"   # gzip, then encrypted with a key made from BOT_TOKEN
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _remote() -> str | None:
    if os.getenv("SYNC_REMOTE"):          # a full URL or path (tests)
        return os.getenv("SYNC_REMOTE")
    repo = os.getenv("SYNC_REPO", "")
    if not repo:
        return None
    token = os.getenv("SYNC_TOKEN", "") or os.getenv("GITHUB_TOKEN", "")
    if token:
        return f"https://x-access-token:{token}@github.com/{repo}.git"
    return f"https://github.com/{repo}.git"   # the laptop's own git credentials


def _git(work: Path, *args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    # a stalled connection (GitHub slow) aborts after 60 s instead of hanging: a hung fetch outlived the bot's
    # restart and kept .git/shallow.lock, so every later sync failed
    net = ["-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=60"]
    r = _run(["git", "-C", str(work), *net, *args], text=not capture)
    if check:
        r.check_returncode()
    return r


def _run(args: list[str], text: bool = True, timeout: float = 300) -> subprocess.CompletedProcess:
    """subprocess.run() that also ends in time when the program left a child of its own behind: git.exe on Windows is
    two programs, and after stopping the first, run() waits for the second for as long as it lives."""
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=text,
                         creationflags=NO_WINDOW)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdin=subprocess.DEVNULL, capture_output=True,
                           creationflags=NO_WINDOW, timeout=30)
        p.kill()
        raise
    return subprocess.CompletedProcess(args, p.returncode, out, err)


def clear_stale_locks(work: Path, older_than: float = 600) -> list[str]:
    """A git command killed half way (the bot restarted mid-fetch) leaves e.g. .git/shallow.lock behind, and every
    later sync fails on it. No git step runs anywhere near 10 minutes (each has a 5-minute limit): such a lock
    is stale."""
    import time
    gone = []
    git = work / ".git"
    if git.exists():
        for lock in list(git.glob("*.lock")) + list(git.glob("refs/**/*.lock")):
            try:
                if time.time() - lock.stat().st_mtime > older_than:
                    lock.unlink()
                    gone.append(lock.name)
            except OSError:
                pass
    return gone


def _workdir() -> Path:
    work = Path(os.getenv("SYNC_DIR", Path(__file__).resolve().parent.parent / ".sync"))
    work.mkdir(parents=True, exist_ok=True)
    clear_stale_locks(work)
    if not (work / ".git").exists():
        _git(work, "init", "-q")
        _git(work, "config", "user.name", "price-bot")
        _git(work, "config", "user.email", "price-bot@users.noreply.github.com")
    return work


def enabled() -> bool:
    return _remote() is not None and bool(_secret())


# ---------- encryption: the repository is public, the shared copy must not be readable ----------
def _secret() -> str:
    return os.getenv("SYNC_KEY", "") or os.getenv("BOT_TOKEN", "")


def _fernet():
    import base64
    import hashlib
    from cryptography.fernet import Fernet
    key = hashlib.sha256(("pricebot-shared-db:" + _secret()).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _seal(raw: bytes) -> bytes:
    return _fernet().encrypt(gzip.compress(raw, 6))


def _open(blob: bytes) -> bytes:
    return gzip.decompress(_fernet().decrypt(blob))


def seal_file(path: str) -> bytes:
    """_seal() for a file, read in steps: the 200 MB database is never in memory, only its 25 MB of gzip."""
    out = io.BytesIO()
    with open(path, "rb") as f, gzip.GzipFile(fileobj=out, mode="wb", compresslevel=6) as z:
        shutil.copyfileobj(f, z, 1 << 20)
    return _fernet().encrypt(out.getbuffer().tobytes())


def open_to_file(blob: bytes, path: str) -> None:
    """_open(), written to a file in steps."""
    raw = io.BytesIO(_fernet().decrypt(blob))
    with gzip.GzipFile(fileobj=raw) as z, open(path, "wb") as f:
        shutil.copyfileobj(z, f, 1 << 20)


# ---------- merge ----------
MERGE_SQL = [
    # newest view of each product wins
    """INSERT INTO products({pcols}) SELECT {pcols} FROM r.products
       WHERE {rows} AND last_seen >= {keep_cut} AND (category = 'mobiles' OR last_seen >= {gone_cut}
                                          OR key IN (SELECT key FROM watches))
       ON CONFLICT(key) DO UPDATE SET
         title=excluded.title, url=excluded.url, image=COALESCE(excluded.image, products.image),
         last_price=excluded.last_price, last_list_price=excluded.last_list_price,
         first_seen=MIN(products.first_seen, excluded.first_seen), last_seen=excluded.last_seen,
         brand=excluded.brand, category=excluded.category, coupon=excluded.coupon,
         coupon_price=excluded.coupon_price, model_key=excluded.model_key, tax=excluded.tax,
         peers=excluded.peers, norm=excluded.norm, inst=excluded.inst, oos_at=excluded.oos_at
       WHERE MAX(excluded.last_seen, COALESCE(excluded.oos_at, 0)) > MAX(products.last_seen, COALESCE(products.oos_at, 0))""",
    """INSERT INTO prices(key, price, ts) SELECT key, price, ts FROM r.prices rp
       WHERE {rows} AND rp.ts >= {keep_cut} AND rp.key IN (SELECT key FROM products) AND NOT EXISTS (SELECT 1 FROM prices p WHERE p.key=rp.key AND p.ts=rp.ts)""",
    """INSERT INTO alerts(chat_id, key, price, ts) SELECT chat_id, key, price, ts FROM r.alerts ra
       WHERE NOT EXISTS (SELECT 1 FROM alerts a WHERE a.chat_id=ra.chat_id AND a.key=ra.key AND a.ts=ra.ts)""",
    """INSERT INTO codes SELECT * FROM r.codes WHERE true
       ON CONFLICT(store, code) DO UPDATE SET details=excluded.details,
         last_seen=MAX(codes.last_seen, excluded.last_seen), first_seen=MIN(codes.first_seen, excluded.first_seen)""",
    "INSERT OR IGNORE INTO users({ucols}) SELECT {ucols} FROM r.users",
    "INSERT OR IGNORE INTO watches(chat_id, key, target, created) SELECT chat_id, key, target, created FROM r.watches",
    """INSERT INTO keywords(chat_id, keyword, created, target, best)
       SELECT chat_id, keyword, created, target, best FROM r.keywords WHERE true
       ON CONFLICT(chat_id, keyword) DO UPDATE SET best=MIN(COALESCE(keywords.best, excluded.best),
                                                            COALESCE(excluded.best, keywords.best))""",
    """INSERT INTO meta(key, value) SELECT key, value FROM r.meta
       WHERE key IN ('digest_day', 'weekly_week') OR key LIKE 'crawled:%' OR key LIKE 'inst:%' OR key LIKE 'q:%' OR key LIKE 'launch:%' OR key LIKE 'mtgt:%'
       ON CONFLICT(key) DO UPDATE SET value=MAX(meta.value, excluded.value)""",
    """INSERT INTO model_watches(chat_id, model, title, best, created)
       SELECT chat_id, model, title, best, created FROM r.model_watches WHERE true
       ON CONFLICT(chat_id, model) DO UPDATE SET best=MIN(model_watches.best, excluded.best),
                                                 created=MAX(model_watches.created, excluded.created)""",
    "INSERT OR IGNORE INTO tombstones(kind, chat_id, ref, ts) SELECT kind, chat_id, ref, ts FROM r.tombstones",
    # what either side deleted stays deleted
    """DELETE FROM watches WHERE EXISTS (SELECT 1 FROM tombstones t WHERE t.kind='watch'
       AND t.chat_id=watches.chat_id AND t.ref=watches.key AND t.ts>=watches.created)""",
    """DELETE FROM keywords WHERE EXISTS (SELECT 1 FROM tombstones t WHERE t.kind='keyword'
       AND t.chat_id=keywords.chat_id AND t.ref=keywords.keyword AND t.ts>=keywords.created)""",
    """DELETE FROM model_watches WHERE EXISTS (SELECT 1 FROM tombstones t WHERE t.kind='model'
       AND t.chat_id=model_watches.chat_id AND t.ref=model_watches.model AND t.ts>=model_watches.created)""",
    # user settings: keep the side that changed them last
    """UPDATE users SET stores=(SELECT stores FROM r.users ru WHERE ru.chat_id=users.chat_id),
              min_drop=(SELECT min_drop FROM r.users ru WHERE ru.chat_id=users.chat_id),
              paused=(SELECT paused FROM r.users ru WHERE ru.chat_id=users.chat_id),
              scope=(SELECT scope FROM r.users ru WHERE ru.chat_id=users.chat_id),
              night=(SELECT night FROM r.users ru WHERE ru.chat_id=users.chat_id),
              bank=(SELECT bank FROM r.users ru WHERE ru.chat_id=users.chat_id),
              changed=(SELECT changed FROM r.users ru WHERE ru.chat_id=users.chat_id)
       WHERE EXISTS (SELECT 1 FROM r.users ru WHERE ru.chat_id=users.chat_id
                     AND COALESCE(ru.changed, 0) > COALESCE(users.changed, 0))""",
]


MERGE_STEP = 4000


def merge_into(db, other_path: str) -> None:
    """Merge another copy of the database into ours (same schema: open it with DB() first)."""
    from .db import DB
    DB(other_path, wal=False).con.close()          # brings an older remote file up to the current schema
    con = db.con
    cols = lambda t: ", ".join(r[1] for r in con.execute(f"PRAGMA table_info({t})"))
    from .db import GONE_DAYS, KEEP_DAYS
    now = int(time.time())
    names = {"pcols": cols("products"), "ucols": cols("users"),
             "keep_cut": now - KEEP_DAYS * 86400, "gone_cut": now - GONE_DAYS * 86400}
    con.commit()                        # ATTACH refuses inside an open transaction
    con.execute("ATTACH DATABASE ? AS r", (other_path,))
    try:
        for sql in MERGE_SQL:
            # the two big tables a slice at a time: the bot writes to this file too while it answers, and one
            # long write would keep it waiting for the whole merge
            big = "{rows}" in sql and ("products" if "r.products" in sql else "prices")
            last = con.execute(f"SELECT COALESCE(MAX(rowid), 0) FROM r.{big}").fetchone()[0] if big else 0
            t = {"products": "products", "prices": "rp"}.get(big, "")
            for start in range(0, last + 1 if big else 1, MERGE_STEP):
                rows = f"{t}.rowid > {start} AND {t}.rowid <= {start + MERGE_STEP}" if big else ""
                con.execute(sql.format(rows=rows, **names))
                con.commit()
        if con.execute("SELECT 1 FROM r.products LIMIT 1").fetchone():      # the names in memory miss these (DB.names)
            con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('merged_rows_at', ?)", (str(time.time()),))
    finally:
        con.commit()
        con.execute("DETACH DATABASE r")


# ---------- exchange ----------
def _seen(work: Path, sha: str | None = None) -> str:
    """The shared copy's commit we last pushed or downloaded (no need to download it again)."""
    f = work / ".git" / "seen-shared"
    if sha:
        f.write_text(sha, encoding="utf-8")
        return sha
    return f.read_text(encoding="utf-8").strip() if f.exists() else ""

def fetch(merged_at: float) -> tuple[str, dict] | None:
    """Download the shared copy if it is newer than the one we merged last: (temp db path, stamp).
    Touches no database, so it can run in a thread."""
    remote = _remote()
    if not remote:
        return None
    work = _workdir()
    try:
        # the shared copy is ~18 MB: ask for its commit id first, and download it only if we haven't seen it
        # (usually the laptop pushed it itself)
        head = _git(work, "ls-remote", remote, f"refs/heads/{BRANCH}", check=False).stdout.split()
        if head and head[0] == _seen(work):
            return None
        r = _git(work, "fetch", "-q", "--depth", "1", remote, BRANCH, check=False)
    except subprocess.TimeoutExpired:
        log.info("sync: GitHub too slow to download the shared copy, trying next time")
        return None
    if r.returncode != 0:
        log.info("sync: no shared copy yet (%s)", (r.stderr or "").strip()[:200])
        return None
    _seen(work, _git(work, "rev-parse", "FETCH_HEAD").stdout.strip())
    stamp = json.loads(_git(work, "show", "FETCH_HEAD:stamp.json").stdout or "{}")
    if stamp.get("saved_at", 0) <= merged_at:
        return None                       # already merged that one
    blob = _run(["git", "-C", str(work), "show", f"FETCH_HEAD:{DATA_FILE}"], text=False).stdout
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        open_to_file(blob, path)
    except Exception:
        os.remove(path)
        log.warning("sync: the shared copy can't be opened (other key or old format), ignoring it")
        return None
    return path, stamp


def apply(db, fetched: tuple[str, dict] | None) -> bool:
    if not fetched:
        return False
    path, stamp = fetched
    try:
        t = time.time()
        merge_into(db, path)
    finally:
        os.remove(path)
    db.meta_set("merged_remote_at", stamp.get("saved_at", 0))
    log.info("sync: merged the %s copy from %s (%.1fs)", stamp.get("runner"),
             time.strftime("%d/%m %H:%M", time.localtime(stamp.get("saved_at", 0))), time.time() - t)
    return True


def pull_merge(db) -> bool:
    """Fetch the shared copy and merge it into ours. True if something was merged."""
    return apply(db, fetch(float(db.meta_get("merged_remote_at", "0") or 0)))


SNAPSHOT_LIMIT = 60     # seconds; on 2026-12-17 a backup waited on a lock for 20+ minutes and froze the bot


def snapshot(db, limit: float = SNAPSHOT_LIMIT) -> tuple[str, float]:
    """Consistent copy of the database in a temp file next to it (D:, not the C: temp folder).
    Copies in steps and gives up after `limit` seconds (sqlite's backup retries a busy lock forever)."""
    path = getattr(db, "path", "") or ""
    folder = (os.path.join(os.path.dirname(os.path.abspath(path)), "tmp")
              if path and not path.startswith((":memory:", "file:")) else tempfile.gettempdir())
    os.makedirs(folder, exist_ok=True)
    fd, snap = tempfile.mkstemp(suffix=".db", dir=folder)
    os.close(fd)
    deadline = time.monotonic() + limit

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError(f"database copy took over {limit:.0f} s")

    out = sqlite3.connect(snap)
    try:
        db.con.backup(out, pages=2000, progress=progress)
    except BaseException:
        out.close()
        os.remove(snap)
        raise
    out.close()
    return snap, time.time()


MAX_SHARED_PRODUCTS = 120_000   # keeps the shared file far below GitHub's 100 MB limit


def shrink_for_sharing(con, max_products: int = MAX_SHARED_PRODUCTS) -> int:
    """Make the shared copy smaller (our own database keeps everything): flat price stretches keep only their
    ends, and past `max_products` the non-phone products whose price never moved and that nobody follows go,
    those seen longest ago first. Returns how many products were left out."""
    from .db import compact_history
    compact_history(con)
    extra = con.execute("SELECT COUNT(*) FROM products").fetchone()[0] - max_products
    dropped = 0
    if extra > 0:
        dropped = con.execute(
            """DELETE FROM products WHERE key IN (
                 SELECT p.key FROM products p
                 WHERE p.category <> 'mobiles' AND p.key NOT IN (SELECT key FROM watches)
                   AND (SELECT COUNT(DISTINCT price) FROM prices h WHERE h.key = p.key) < 2
                 ORDER BY p.last_seen LIMIT ?)""", (extra,)).rowcount
        con.execute("DELETE FROM prices WHERE key NOT IN (SELECT key FROM products)")
    con.commit()
    return dropped


def upload(snap: str, saved_at: float, runner: str) -> bool:
    """Compress and push a snapshot as the shared copy (slow; fine to run in a thread)."""
    remote = _remote()
    if not remote:
        return False
    work = _workdir()
    try:
        out = sqlite3.connect(snap)
        shrink_for_sharing(out)
        out.execute("VACUUM")
        out.close()
        (work / DATA_FILE).write_bytes(seal_file(snap))
    finally:
        os.remove(snap)
    (work / "stamp.json").write_text(json.dumps({"saved_at": saved_at, "runner": runner}), encoding="utf-8")
    _git(work, "add", DATA_FILE, "stamp.json")
    tree = _git(work, "write-tree").stdout.strip()
    commit = _git(work, "commit-tree", tree, "-m", f"shared database ({runner})").stdout.strip()
    try:
        r = _git(work, "push", "-q", "-f", remote, f"{commit}:refs/heads/{BRANCH}", check=False)
    except subprocess.TimeoutExpired:
        log.warning("sync: GitHub too slow to take the shared copy, trying next time")
        return False
    if r.returncode == 0:
        _seen(work, commit)
    if r.returncode != 0:
        log.warning("sync: push failed: %s", (r.stderr or "").strip()[:300])
        return False
    _git(work, "gc", "-q", "--prune=now", check=False)
    log.info("sync: saved shared copy (%.1f MB)", (work / DATA_FILE).stat().st_size / 1e6)
    return True


BACKUP_EVERY = 6 * 3600
PUSH_EVERY = 3600   # the merge is a union, so saving less often loses nothing; it only keeps the repo lean


def push_due(db, served: bool = False) -> bool:
    """served: a server already has our news, so the copy on GitHub is only the backup (four times a day)."""
    return time.time() - float(db.meta_get("pushed_at", "0") or 0) >= (BACKUP_EVERY if served else PUSH_EVERY)


def mark_pushed(db, at: float) -> None:
    db.meta_set("merged_remote_at", at)   # our own copy needs no merging back
    db.meta_set("pushed_at", at)


def push(db, runner: str) -> bool:
    snap, at = snapshot(db)
    ok = upload(snap, at, runner)
    if ok:
        mark_pushed(db, at)
    return ok
