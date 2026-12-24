"""The backup server on a host that runs a program only while it answers a request (PythonAnywhere's free plan).

One process, no threads, nothing in the background, and only the addresses on the host's list can be reached:
Telegram and GitHub, not the stores. So it answers people from the prices the other copies gave it (POST /sync), and
crawls nothing. The WSGI file that deploy/pythonanywhere.py writes imports `application` from here.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from concurrent.futures import Future, ThreadPoolExecutor

os.environ.setdefault("ROLE", "backup")
os.environ.setdefault("WEBAPP_DIR", "")

from . import servers  # noqa: E402
from .server import Web  # noqa: E402

log = logging.getLogger("pricebot.wsgi")


class Inline(ThreadPoolExecutor):
    """asyncio sends slow work (and every name lookup) to threads. Here a thread would never run, so it is done on
    the spot: there is only one request at a time anyway."""

    def submit(self, fn, /, *args, **kwargs):
        f: Future = Future()
        try:
            f.set_result(fn(*args, **kwargs))
        except BaseException as e:
            f.set_exception(e)
        return f


class Backup(Web):
    def __init__(self):
        super().__init__(self.handle)
        self.tried = 0.0

    async def handle(self, update) -> None:
        await self.bot.app.process_update(update)

    def health(self) -> dict:
        from .config import Config
        return {**super().health(), "empty": self.bot is None and not os.path.exists(Config().db_path)}

    async def answer(self, method, path, headers, body):
        if self.bot is None and path != "/boot":
            await self.bring_up()
        return await super().answer(method, path, headers, body)

    async def bring_up(self) -> None:
        """The bot itself, on the first request after the host (re)started the program."""
        from .config import Config
        cfg = Config()
        if not os.path.exists(cfg.db_path) or time.time() - self.tried < 5:
            return
        self.tried = time.time()
        from .bot import PriceBot
        bot = PriceBot(cfg)
        bot.scanner.offline = True
        bot.scanner.TOP_TTL = bot.WEEK_TTL = 3 * 86400     # the lists come with the prices
        try:
            await bot.app.initialize()
        except Exception as e:                       # Telegram not reachable: the next request tries again
            log.warning("wsgi: starting: %s", e)
            bot.db.con.close()
            return
        bot.load_last_run()
        from . import worker
        worker.load_lists(bot)
        bot.db.names()
        self.bot = bot

    async def boot(self, body: bytes) -> tuple[int, str, bytes]:
        try:
            if servers.unseal(body) != b"boot":
                raise ValueError
        except Exception:
            return self._json(403, {"at": int(time.time())})
        from . import worker
        from .config import Config
        cfg = Config()
        if os.path.exists(cfg.db_path):
            return self._json(200, {"already": True})
        worker.boot(cfg.db_path)
        return self._json(200, {})


logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
for _noisy in ("httpx", "apscheduler"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)
_loop = None
_box = Backup()


def _run(coroutine):
    """One event loop for the program's whole life, made on the first request: the host copies the program before it."""
    global _loop
    if _loop is None:
        _loop = asyncio.new_event_loop()
        _loop.set_default_executor(Inline(max_workers=1))
        asyncio.set_event_loop(_loop)
    return _loop.run_until_complete(coroutine)


_WORDS = {200: "OK", 403: "Forbidden", 404: "Not Found", 413: "Payload Too Large", 500: "Internal Server Error",
          503: "Service Unavailable"}


def application(environ, start_response):
    path = environ.get("PATH_INFO") or "/"
    headers = {k[5:].replace("_", "-").lower(): v for k, v in environ.items() if k.startswith("HTTP_")}
    length, limit = int(environ.get("CONTENT_LENGTH") or 0), _box.limit(path, headers)
    code, kind, out = 413 if limit else 403, "text/plain", b""
    if length <= limit:
        try:
            body = environ["wsgi.input"].read(length) if length else b""
            code, kind, out = _run(_box.answer(environ["REQUEST_METHOD"], path, headers, body))
        except Exception:
            log.exception("wsgi: %s failed", path[:20])
            code, kind, out = 500, "text/plain", b""
    start_response(f"{code} {_WORDS.get(code, 'OK')}", [("Content-Type", kind), ("Content-Length", str(len(out)))])
    return [out]
