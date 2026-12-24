"""The heavy work in a process of its own: a crawl, the evening summary, the weekly report.

One crawl saves ten thousand prices, compares each with its history and writes the Mini App's files. Done inside the
bot it froze every reply: 250 times in a week the bot stood still for more than ten seconds. Here it runs beside the
bot on the same database (WAL: neither waits for the other). What it wants to tell people goes to the outbox, and the
bot sends it. When it ends, all its memory goes back to the machine, which is what a 0.5 GB server needs.

    python -m pricebot.worker crawl [--quiet]     also checks the watched products when an hour has passed
    python -m pricebot.worker digest | weekly
    python -m pricebot.worker lists               works out /top, /week, /drops and /upgrade, for the bot to answer from
    python -m pricebot.worker boot                first start on an empty disk: the shared copy from GitHub

The bot starts it with start(); --child: it stops when the bot that started it is gone.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import pickle
import sqlite3
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger("pricebot.worker")

BUSY = 75            # exit code: another crawl is still running
KINDS = ("crawl", "digest", "weekly", "lists", "boot")
LIMIT_S = {"crawl": 50 * 60, "digest": 15 * 60, "weekly": 15 * 60, "lists": 15 * 60, "boot": 15 * 60}


# ---------- one at a time ----------
class Lock:
    """An OS lock on a file: held by one process, gone with it, however it ends."""

    def __init__(self, path: str):
        self.path, self.f = path, None

    def take(self) -> bool:
        self.f = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.f.close()
            self.f = None
            return False

    def free(self) -> None:
        if self.f:
            self.f.close()
            self.f = None


def lists_file(db_path: str) -> Path:
    """Where the worker leaves the finished lists (/top, /week, /drops, /upgrade) for the bot."""
    return Path(str(db_path) + ".lists")


class _Pickler(pickle.Pickler):
    def reducer_override(self, obj):
        if isinstance(obj, sqlite3.Row):
            from .db import PlainRow            # not from here: this file is "__main__" in the worker, not in the bot
            return PlainRow, (dict(zip(obj.keys(), tuple(obj))),)
        return NotImplemented


def pack_lists(data: dict) -> bytes:
    out = io.BytesIO()
    _Pickler(out, protocol=pickle.HIGHEST_PROTOCOL).dump(data)
    return out.getvalue()


RULES = 2                   # what counts as a deal: lists made by older rules are worked out again


def save_lists(bot) -> None:
    path = lists_file(bot.db.path)
    data = {"rules": RULES, "top": {k: v[:3] for k, v in bot.scanner.__dict__.get("_top_cache", {}).items()},
            "week": dict(bot.__dict__.get("_week_cache", {})), "texts": bot.__dict__.get("_texts", {})}
    write_lists(path, pack_lists(data))


def write_lists(path: Path, raw: bytes) -> None:
    part = path.with_suffix(".part")
    part.write_bytes(raw)
    os.replace(part, path)


def load_lists(bot) -> int:
    """The lists as the worker left them (our own file, next to the database; or another copy's, sealed with our key).
    Returns how many are new."""
    path = lists_file(bot.db.path)
    try:
        data = pickle.loads(path.read_bytes())
    except FileNotFoundError:
        return 0
    except Exception as e:                      # written by another version of the bot: worked out again
        log.info("worker: the saved lists can't be read (%s)", type(e).__name__)
        return 0
    top = bot.scanner.__dict__.setdefault("_top_cache", {})
    stock = getattr(bot.db, "stock_version", 0)
    n = 0
    if data.get("rules") != RULES:
        data["top"] = {}
    for k, (at, limit, result) in data.get("top", {}).items():
        if k not in top or top[k][0] < at:
            top[k] = (at, limit, result, stock)
            n += 1
    for k in [k for k in top if k not in data["top"] and time.time() - top[k][0] > 60]:
        del top[k]                              # a list somebody asked for: older than this crawl
    for name in ("week", "texts"):
        mine = bot.__dict__.setdefault("_week_cache" if name == "week" else "_texts", {})
        for k, v in data.get(name, {}).items():
            if k not in mine or mine[k][0] < v[0]:
                mine[k] = v
                n += 1
    return n


# ---------- the bot's side ----------
async def start(bot, kind: str, *flags: str) -> int | None:
    """Run one job in its own process and wait for it. Its log lines go where the bot's go. None: stopped by us."""
    env = {**os.environ, "DB_PATH": os.path.abspath(bot.db.path), "DB_WAL": "1", "PYTHONIOENCODING": "utf-8",
           "PYTHONUNBUFFERED": "1"}
    opts: dict = {}
    if os.name == "nt":                          # no window, and the laptop's owner comes first
        opts["creationflags"] = 0x08000000 | 0x00004000
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pricebot.worker", kind, "--child", *flags, stdin=asyncio.subprocess.PIPE, env=env,
        cwd=str(Path(__file__).resolve().parent.parent), **opts)
    bot.__dict__.setdefault("_workers", set()).add(proc)
    try:
        return await asyncio.wait_for(proc.wait(), LIMIT_S[kind])
    except asyncio.TimeoutError:
        log.error("worker: %s took over %d minutes: stopped", kind, LIMIT_S[kind] // 60)
        proc.kill()
        await proc.wait()
        return None
    finally:
        bot._workers.discard(proc)
        if proc.returncode is None:              # the bot is closing down
            try:
                proc.terminate()
            except ProcessLookupError:
                pass


# ---------- the worker's side ----------
def _stop_with_parent() -> None:
    """The bot holds the other end of our stdin: when that closes, the bot is gone and so are we."""
    # On Windows a program that starts with a stdin somebody is reading from waits for that read to end, for ever: git
    # hung so inside the first crawl. The programs we start get an empty stdin, and the pipe is kept for the watch alone
    pipe, empty = os.dup(0), os.open(os.devnull, os.O_RDONLY)
    os.dup2(empty, 0)
    os.close(empty)
    if os.name == "nt":
        import ctypes
        import msvcrt
        kernel = ctypes.WinDLL("kernel32")
        kernel.SetStdHandle.argtypes = [ctypes.c_ulong, ctypes.c_void_p]
        kernel.SetStdHandle(0xFFFFFFF6, msvcrt.get_osfhandle(0))          # STD_INPUT_HANDLE

    def watch() -> None:
        try:
            while os.read(pipe, 1):
                pass
        except Exception:
            pass
        log.info("worker: the bot stopped, stopping too")
        logging.shutdown()
        os._exit(0)
    threading.Thread(target=watch, name="parent", daemon=True).start()


async def crawl(bot, quiet: bool) -> None:
    bot.scanner.quiet = quiet
    await bot.crawl_job(None)
    if bot.scanner.last_run:
        bot.db.meta_set("last_run", json.dumps(bot.scanner.last_run))
    if not quiet and time.time() - float(bot.db.meta_get("last_watch", "0") or 0) >= bot.cfg.watch_minutes * 60 - 300:
        bot.db.meta_set("last_watch", time.time())
        await bot.scanner.scan_watches()
    save_lists(bot)


def boot(db_path: str) -> bool:
    """An empty disk: start from the shared copy on GitHub (public, sealed with a key only the bot has)."""
    import httpx
    from . import sync
    from .db import DB
    repo = os.getenv("BOOT_REPO", "") or os.getenv("SYNC_REPO", "")
    base = os.getenv("BOOT_URL", "") or f"https://raw.githubusercontent.com/{repo}/{sync.BRANCH}"
    with httpx.Client(timeout=120, follow_redirects=True) as http:
        stamp = http.get(f"{base}/stamp.json").raise_for_status().json()
        blob = http.get(f"{base}/{sync.DATA_FILE}").raise_for_status().content
    part = db_path + ".part"
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    sync.open_to_file(blob, part)
    del blob
    db = DB(part, wal=False)
    n = db.stats()
    # what the laptop read since it last saved this copy comes with its next exchange; a copy that was cut to fit
    # GitHub's file limit lacks more than that: the laptop sends a week's products
    known = 0 if n["products"] >= sync.MAX_SHARED_PRODUCTS else float(stamp.get("saved_at", 0)) - 2 * 3600
    for who in ("laptop", "cloud"):
        db.meta_set(f"linked:{who}", known)
    # how the stores treated the copy that saved this: this one asks from its own address, and keeps its own pauses
    db.con.execute("DELETE FROM meta WHERE key LIKE 'blocked:%' OR key LIKE 'blockstreak:%' OR key LIKE 'asked:%' "
                   "OR key LIKE 'health:%'")
    db.con.commit()
    db.meta_set("merged_remote_at", stamp.get("saved_at", 0))
    db.con.close()
    os.replace(part, db_path)
    log.info("worker: started from the shared copy of %s: %d products, %d people",
             time.strftime("%d/%m %H:%M", time.gmtime(stamp.get("saved_at", 0))), n["products"], n["users"])
    return True


async def run(kind: str, quiet: bool) -> int:
    from .config import Config
    cfg = Config()
    lock = Lock(cfg.db_path + (".crawl.lock" if kind == "crawl" else ".job.lock"))
    if not lock.take():
        log.info("worker: another one is still running, leaving it to finish")
        return BUSY
    if kind == "boot":
        return 0 if boot(cfg.db_path) else 1
    from .bot import PriceBot
    bot = PriceBot(cfg)
    bot.in_worker = True                        # deliver() only queues: the bot does the sending
    try:
        if kind == "crawl":
            await crawl(bot, quiet)
        elif kind == "digest":
            await bot.daily_digest(None)
        elif kind == "weekly":
            await bot.weekly_report()
        elif kind == "lists":
            await bot.warm_top()
            save_lists(bot)
    finally:
        await bot.http.aclose()
        bot.db.con.commit()
        bot.db.con.close()
        lock.free()
    return 0


def main(argv: list[str]) -> int:
    kind = argv[0] if argv else ""
    if kind not in KINDS:
        print(__doc__)
        return 2
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    for noisy in ("httpx", "apscheduler"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if "--child" in argv:
        _stop_with_parent()
    if os.name != "nt":
        os.nice(10)                             # one small processor: people's messages come first
    try:
        return asyncio.run(run(kind, "--quiet" in argv))
    except Exception:
        log.exception("worker: %s failed", kind)
        return 1


if __name__ == "__main__":
    code = main(sys.argv[1:])
    logging.shutdown()
    os._exit(code)                              # the stdin thread never ends by itself
