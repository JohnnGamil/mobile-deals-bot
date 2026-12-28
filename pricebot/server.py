"""The bot on a free server: Telegram delivers the messages to it, and the other copies exchange news with it.

Two kinds of server, one set of answers (class Web):

  * A container that is always on (Railway, or any machine with Docker), ROLE=main: `python -m pricebot.server`.
    It answers, crawls the stores that accept a server's address while the laptop is off, sends the alerts and the
    evening summary, and keeps an eye on its free allowance (budget.py).
  * A small web host that only runs while a request is being answered (PythonAnywhere), ROLE=backup: wsgi.py.
    It answers people from the prices it was last given, and nothing else.

GET  /health      is it well, and since when it knows what (nothing about people)
POST /tg/<...>    a message from Telegram (secret path and secret header)
POST /sync        what changed on another copy, answered with what changed here (servers.py)
POST /boot        backup only: fetch the shared copy from GitHub, on an empty disk
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import signal
import sys
import time
from collections import OrderedDict

from . import servers

log = logging.getLogger("pricebot.server")

STARTED = time.time()


def role() -> str:
    return os.getenv("ROLE", "main")


def public_url() -> str:
    """This server's own https address."""
    url = os.getenv("PUBLIC_URL", "") or os.getenv("RENDER_EXTERNAL_URL", "")
    if not url and os.getenv("RAILWAY_PUBLIC_DOMAIN"):
        url = "https://" + os.environ["RAILWAY_PUBLIC_DOMAIN"]
    return url.rstrip("/")


def version() -> str:
    try:
        from pathlib import Path
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()[:12]
    except OSError:
        return ""


class Web:
    """Every request a server answers, whatever carries it (uvicorn or a WSGI host)."""

    def __init__(self, feed=None):
        self.bot = None                 # not there yet: the database is on its way
        self.feed = feed                # what to do with a message from Telegram
        self.resting = ""               # why another server should answer for now
        self.stage = "database"         # what it is waiting for until it is ready
        self.meter = None
        self.done: OrderedDict[int, bool] = OrderedDict()
        self.busy = asyncio.Lock()      # one exchange at a time

    def limit(self, path: str, headers: dict) -> int:
        """How many bytes this request may bring. Only our own copies may send more than a message."""
        if path in ("/sync", "/boot"):
            return servers.MAX_BODY if servers.pass_ok(headers.get("x-link", "")) else 0
        return 1024 * 1024

    # ---------- the answers ----------
    async def answer(self, method: str, path: str, headers: dict, body: bytes) -> tuple[int, str, bytes]:
        if path in ("/", "/health"):
            return self._json(200, self.health())
        if method != "POST":
            return self._json(404, {"error": "not here"})
        if path == servers.hook_path():
            return await self.telegram(headers, body)
        if path == "/sync":
            return await self.sync(body)
        if path == "/boot":
            return await self.boot(body)
        return self._json(404, {"error": "not here"})

    @staticmethod
    def _json(code: int, data: dict) -> tuple[int, str, bytes]:
        return code, "application/json", json.dumps(data).encode()

    def health(self) -> dict:
        out = {"bot": servers.secret("who")[:12], "ready": self.bot is not None, "role": role(), "v": version(),
               "at": int(time.time()), "up": int(time.time() - STARTED), "resting": self.resting}
        if self.bot is None:
            out["stage"] = self.stage
        else:
            db = self.bot.db
            out["linked"] = {w: float(db.meta_get(f"linked:{w}", "0") or 0) for w in ("laptop", "cloud")}
            out["crawled"] = int((self.bot.scanner.last_run or {}).get("at", 0))
            if self.meter is not None and self.meter.on:
                out["spent"] = round(self.meter.spent(), 2)
        return out

    async def telegram(self, headers: dict, body: bytes) -> tuple[int, str, bytes]:
        if not hmac.compare_digest(headers.get("x-telegram-bot-api-secret-token", ""), servers.hook_secret()):
            return self._json(403, {})
        if self.bot is None:
            return self._json(503, {})              # Telegram keeps the message and tries again
        from telegram import Update
        try:
            update = Update.de_json(json.loads(body), self.bot.app.bot)
        except Exception:
            log.exception("server: a message from Telegram can't be read")
            return self._json(200, {})              # asking for it again wouldn't help
        if update is not None and update.update_id not in self.done:     # Telegram repeats what it wasn't sure about
            self.done[update.update_id] = True
            while len(self.done) > 1000:
                self.done.popitem(last=False)
            await self.feed(update)
        return self._json(200, {})

    async def sync(self, body: bytes) -> tuple[int, str, bytes]:
        if self.bot is None:
            return self._json(503, {})
        db = self.bot.db
        folder = servers.temp_folder(db)
        try:
            path = await asyncio.to_thread(servers.unpack, body, folder)
        except Exception as e:
            log.info("server: an exchange was refused (%s)", type(e).__name__)
            return self._json(403, {"at": int(time.time())})
        async with self.busy:
            t = time.time()
            try:
                note = await asyncio.to_thread(servers.take_in, db, path)
            finally:
                os.remove(path)
            who, rows = note.get("from", ""), note.get("rows") == "1"
            db.meta_set(f"seen:{who}", int(t))
            if rows:
                db.meta_set(f"linked:{who}", note.get("at", 0))
            if rows:
                db.stock_version = getattr(db, "stock_version", 0) + 1    # something may have sold out over there
            self.bot.load_last_run()
            given = bool(note.get("lists")) and await asyncio.to_thread(self.keep_lists, note["lists"])
            back = await asyncio.to_thread(servers.delta, db, float(note.get("since", 0) or 0) - servers.MARGIN, rows,
                                           {"at": t, "rows": int(rows)})
            try:
                blob = await asyncio.to_thread(servers.pack, back)
            finally:
                os.remove(back)
        if rows:
            log.info("server: exchanged with %s: got %.1f MB, sent %.1f MB in %.0f s", who, len(body) / 1e6,
                     len(blob) / 1e6, time.time() - t)
            if not given:
                self.after_exchange()
        return 200, "application/octet-stream", blob

    def keep_lists(self, coded: str) -> int:
        """/top, /week... as the other copy worked them out from the same prices."""
        import base64
        from . import worker
        worker.write_lists(worker.lists_file(self.bot.db.path), base64.b64decode(coded))
        return worker.load_lists(self.bot)

    def after_exchange(self) -> None:
        """New prices came in without lists: the container works them out again (see Container)."""

    async def boot(self, body: bytes) -> tuple[int, str, bytes]:
        return self._json(404, {})


# ---------- the container ----------
class Container(Web):
    CLAIM_EVERY = 200        # and under five minutes: a quiet service on the Free plan is put to sleep
    LISTS_EVERY = 55 * 60

    def __init__(self):
        super().__init__(self.queue)
        self._claimed = 0.0
        self._lists_at = 0.0
        self._warming = None

    async def queue(self, update) -> None:
        await self.bot.app.update_queue.put(update)

    async def asgi(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        limit = self.limit(scope["path"], headers)
        body = bytearray()
        while True:
            m = await receive()
            if m["type"] == "http.disconnect":
                return
            body += m.get("body", b"")
            if len(body) > limit:
                await self._send(send, 413 if limit else 403, "text/plain", b"")
                return
            if not m.get("more_body"):
                break
        try:
            code, kind, out = await self.answer(scope["method"], scope["path"], headers, bytes(body))
        except Exception:
            log.exception("server: %s failed", scope["path"][:20])
            code, kind, out = 500, "text/plain", b""
        await self._send(send, code, kind, out)

    @staticmethod
    async def _send(send, code: int, kind: str, body: bytes) -> None:
        await send({"type": "http.response.start", "status": code, "headers": [
            (b"content-type", kind.encode()), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    # ---------- its own rounds ----------
    def laptop_on(self) -> bool:
        return time.time() - float(self.bot.db.meta_get("seen:laptop", "0") or 0) < servers.FRESH_S

    def may_crawl(self) -> str | None:
        """Why not to crawl now. The laptop reads every store from a home address and sends its own alerts, so while it
        is on the server only answers."""
        if self.laptop_on():
            return "the laptop reads the stores"
        state = self.meter.state() if self.meter else "ok"
        if state == "rest":
            return "the month's free allowance is nearly used up"
        last = float((self.bot.scanner.last_run or {}).get("at", 0) or 0)
        if state == "save" and time.time() - last < 3 * 3600:
            return "saving the free allowance"
        return None

    KEEP_CACHED = 120_000_000        # of the database's pages: fast searches for about a dollar a month

    def files(self) -> list[str]:
        p = self.bot.db.path
        return [p, p + "-wal"]

    async def round(self, c=None) -> None:
        """Every minute: the bill, the memory, and whether Telegram still sends its messages here."""
        from . import budget
        if self.meter:
            await asyncio.to_thread(self.meter.tick)
            rest = self.meter.state() == "rest"
            if rest and not self.resting:
                self.resting = f"until {self.meter.until()}"
                log.warning("server: the month's free allowance is nearly used up, resting %s", self.resting)
                await self.bot.tell_owner([f"🔋 السيرفر المجاني خلّص رصيد الشهر، وهيرتاح لحد {self.meter.until()}. "
                                           "الرد اتنقل للنسخة الاحتياطية لوحده."])
            elif not rest and self.resting:
                self.resting = ""
                self._claimed = 0
        if time.time() - self._claimed >= self.CLAIM_EVERY:
            self._claimed = time.time()
            try:
                await self.claim()
            except Exception as e:
                log.info("server: can't ask Telegram about the webhook (%s)", type(e).__name__)
        await asyncio.to_thread(budget.give_back)
        if budget.cached_now() > self.KEEP_CACHED:
            await asyncio.to_thread(budget.drop_cache, self.files())
        await self.bot.missed_summaries()            # a free server may restart at any minute, 20:00 included

    async def claim(self, first: bool = False) -> None:
        """A server that just started takes the messages; later it only picks them up when they go nowhere (moving
        them between servers is the referee's work, see servers.py)."""
        tg, mine = self.bot.app.bot, public_url()
        if self.resting:
            ref = servers.Referee(tg, patience=1)
            if await ref.look() is None:
                await ref.release()              # nobody else: the laptop or a GitHub run will ask Telegram
            return
        if not mine:
            return
        info = await tg.get_webhook_info()
        if info.url == mine + servers.hook_path():
            return
        if first or not info.url:
            await servers.Referee(tg).point(mine)

    def after_exchange(self) -> None:
        if time.time() - self._lists_at < self.LISTS_EVERY or (self._warming and not self._warming.done()):
            return
        self._lists_at = time.time()
        self._warming = asyncio.create_task(self.bot.make_lists())

    # ---------- its life ----------
    async def bring_up(self, cfg) -> None:
        """The database (from the shared copy, on an empty disk), then the bot."""
        from . import budget, worker
        from .bot import PriceBot

        class NoBot:                                  # worker.start() only needs to know where the database is
            db = type("Where", (), {"path": cfg.db_path})
        while not os.path.exists(cfg.db_path):
            code = await worker.start(NoBot(), "boot")
            if code == 0 or not (os.getenv("BOOT_REPO") or os.getenv("SYNC_REPO") or os.getenv("BOOT_URL")):
                break
            log.warning("server: the shared copy didn't come (%s), trying again in a minute", code)
            await asyncio.sleep(60)
        bot = PriceBot(cfg)
        bot.load_last_run()
        bot.scanner.TOP_TTL = bot.WEEK_TTL = 8 * 3600      # renewed with every crawl and exchange, never on demand
        await asyncio.to_thread(worker.load_lists, bot)    # before the first question: /top as it was
        self.meter = budget.Meter(bot.db)
        bot.may_crawl = self.may_crawl
        bot.meter = self.meter
        app, self.stage = bot.app, "telegram"
        for attempt in range(1000):
            try:
                await app.initialize()
                break
            except Exception as e:                    # Telegram not reachable yet: the server stays up and tries on
                log.warning("server: starting: %s", e)
                await asyncio.sleep(min(60, 5 * (attempt + 1)))
        await app.start()
        if app.post_init:
            await app.post_init(app)
        app.job_queue.run_repeating(self.round, 60, first=30, name="round",
                                    job_kwargs={"max_instances": 1, "coalesce": True})
        self.bot = bot
        await self.claim(first=True)
        self._claimed = time.time()
        await asyncio.to_thread(budget.give_back, budget.code_files())
        await asyncio.to_thread(budget.drop_cache, self.files())
        log.info("server: ready (%s), %d MB in use", version() or "no version", budget.memory_now() // 1_000_000)

    async def shut(self) -> None:
        if self.bot is None:
            return
        for proc in list(self.bot.__dict__.get("_workers", ())):
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        await self.bot.app.stop()
        await self.bot.app.shutdown()
        await self.bot.http.aclose()
        self.bot.db.con.commit()
        self.bot.db.con.close()


async def serve() -> int:
    import uvicorn
    from .config import Config
    from .watchdog import Watchdog, keep_beating
    os.environ.setdefault("DB_WAL", "1")
    cfg = Config()
    if not cfg.bot_token:
        log.error("BOT_TOKEN is missing: set it among the service's variables")
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(cfg.db_path)), exist_ok=True)
    box = Container()
    http = uvicorn.Server(uvicorn.Config(box.asgi, host="0.0.0.0", port=int(os.getenv("PORT", "8080")),
                                         interface="asgi3", lifespan="off", log_level="warning", access_log=False,
                                         timeout_graceful_shutdown=8))
    beats = asyncio.create_task(keep_beating(Watchdog().start()))
    serving = asyncio.create_task(http.serve())       # /health answers from the first second
    up = asyncio.create_task(box.bring_up(cfg))
    await asyncio.wait({serving, up}, return_when=asyncio.FIRST_COMPLETED)
    if up.done() and up.exception():
        log.error("server: the bot didn't start", exc_info=up.exception())
        http.should_exit = True
    await serving
    up.cancel()
    beats.cancel()
    await box.shut()
    return 1 if up.done() and not up.cancelled() and up.exception() else 0


def main() -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    for noisy in ("httpx", "apscheduler", "uvicorn"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    sys.exit(asyncio.run(serve()))


if __name__ == "__main__":
    main()
