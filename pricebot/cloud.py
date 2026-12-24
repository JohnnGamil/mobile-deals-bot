"""One scheduled run, for GitHub Actions (python -m pricebot.cloud).

What a run does depends on who is awake (see servers.py):
  * a server that does everything answers (ROLE=main): care() only. Take its news, put the Mini App's fresh prices
    online, keep a backup of the database. Two minutes, a few times a day.
  * only the small backup server answers people: this run crawls, sends the alerts, and gives it the new prices.
  * nobody answers: the run does all of it, as long as nobody else can:
      1. answers the Telegram messages that arrived since the last run,
      2. crawls all phones (in a process beside it, see worker.py) and sends deal / coupon alerts,
      3. checks products tracked by link (every WATCH_MINUTES),
      4. sends the daily digest after 20:00 Cairo time (once a day),
      5. keeps answering Telegram messages for POLL_SECONDS, then exits.

State (prices, users, the Telegram update offset) lives in the SQLite file,
which the workflow keeps between runs with actions/cache.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram.error import Conflict, NetworkError, TimedOut

from .config import Config

log = logging.getLogger("pricebot.cloud")
CAIRO = ZoneInfo("Africa/Cairo")


def meta_get(db, key: str, default: str = "") -> str:
    db.con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    row = db.con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def meta_set(db, key: str, value) -> None:
    db.con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    db.con.execute("INSERT INTO meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, str(value)))
    db.con.commit()


async def pump_updates(bot, seconds: float, until: asyncio.Event | None = None) -> int:
    """Fetch and handle Telegram updates for `seconds` (0 = just the pending ones), or until the event is set.
    Alerts waiting in the outbox go out meanwhile, each in its turn."""
    app, db = bot.app, bot.db
    handled = 0
    deadline = time.time() + seconds
    while True:
        ending = until.is_set() if until is not None else time.time() >= deadline
        wait = 0 if ending else 10 if until is not None else int(max(0, min(25, deadline - time.time())))
        offset = int(meta_get(db, "update_offset", "0") or 0)
        try:
            updates = await app.bot.get_updates(offset=offset or None, timeout=wait,
                                                allowed_updates=["message", "callback_query", "inline_query"])
        except Conflict:
            # someone else (the laptop) is polling: it has the bot, stop asking for this run
            log.warning("get_updates: another copy is answering Telegram; not polling for the rest of this run")
            return handled
        except TimedOut as e:
            log.warning("get_updates: %s", e)
            updates = []
        except NetworkError as e:                 # a dropped connection isn't the end of the run
            log.warning("get_updates: %s", e)
            updates = []
            await asyncio.sleep(3)
        for u in updates:
            try:
                await app.process_update(u)
            except Exception:
                log.exception("update %s failed", u.update_id)
            meta_set(db, "update_offset", u.update_id + 1)
            handled += 1
        if hasattr(bot, "drain_outbox"):
            await bot.drain_outbox()
        # Telegram counts a message as answered when we ask for the next one: never leave right after answering, or
        # whoever asks next (the laptop) gets it again
        if ending and not updates:
            return handled


def tell_workflow(name: str, value: str) -> None:
    """A step output (bot.yml): the next run is started at once, or after half an hour's pause."""
    path = os.getenv("GITHUB_OUTPUT", "")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


async def send_waiting(bot, seconds: float, until: asyncio.Event | None = None) -> None:
    """The outbox alone, while a server answers people."""
    deadline = time.time() + seconds
    while (not until.is_set()) if until is not None else (time.time() < deadline and bot.db.outbox_count()):
        await bot.drain_outbox()
        await asyncio.sleep(5)


async def care(bot) -> None:
    """A server does the bot's work: bring its news here, put the Mini App's prices online, keep the backup."""
    from . import sync, webexport
    await bot.sync_job()                          # RUNNER=cloud: only the exchange with the servers
    folder = bot.cfg.webapp_dir
    if folder:
        await asyncio.to_thread(webexport.write, bot.db, folder, bot.scanner.deals_for_app)
        await bot.publish_webapp()
    if sync.enabled() and sync.push_due(bot.db, served=True):
        sync.push(bot.db, "cloud")


async def main() -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    os.environ.setdefault("DB_WAL", "1")     # the crawl process writes while this one answers
    cfg = Config()
    if not cfg.bot_token:
        sys.exit("BOT_TOKEN is missing")
    started = time.time()
    poll_seconds = float(os.getenv("POLL_SECONDS", "180"))
    script_seconds = float(os.getenv("SCRIPT_SECONDS", "0") or 0)   # 0 = no limit
    # a forced test run while the laptop is on: crawl and sync only. The laptop answers Telegram,
    # sends the alerts and the digest; asking Telegram for messages here would clash with it.
    quiet = os.getenv("LAPTOP_ON") == "true"

    from .bot import PriceBot
    bot = PriceBot(cfg)
    app = bot.app
    bot.load_last_run()
    from . import sync
    if sync.enabled():
        try:
            sync.pull_merge(bot.db)          # what the laptop (or the last cloud run) saved
        except Exception:
            log.exception("sync pull failed")
    owner = os.getenv("OWNER_CHAT_ID", "").strip()
    if owner.lstrip("-").isdigit():
        bot.db.ensure_user(int(owner))   # the owner stays subscribed even on a fresh database
    for attempt in range(4):          # Telegram didn't answer once: a whole run was lost over it
        try:
            await app.initialize()
            break
        except NetworkError as e:
            if attempt == 3:
                raise
            log.warning("starting: %s, trying again", e)
            await asyncio.sleep(5 * (attempt + 1))
    # no polling loop, no job queue: we drive everything here
    from . import servers
    referee = servers.Referee(app.bot, patience=1)
    try:
        served = await referee.look(tries=4) if servers.listed() and not quiet else None
        if served and referee.main:
            log.info("a server is running the bot: only the Mini App and the backup from here")
            tell_workflow("served", "true")
            await care(bot)
            return
        if not served and not quiet:
            await referee.release()               # nobody else answers: Telegram's messages come here
        if meta_get(bot.db, "menu_set") != "2":
            await bot._set_menu(app)
            meta_set(bot.db, "menu_set", "2")

        if quiet:
            log.info("the laptop is on: crawling only, no Telegram polling or messages from this run")
        elif served:
            log.info("the backup server answers people: this run crawls and sends the alerts")
        else:
            n = await pump_updates(bot, 0)
            log.info("answered %d waiting messages", n)

        if quiet:
            bot.scanner.quiet = True
            await bot.crawl_tick()
        else:
            # the crawl takes about 10 minutes, in a process of its own: people are answered meanwhile, at once
            crawled = asyncio.Event()
            answering = asyncio.create_task(send_waiting(bot, 0, crawled) if served else pump_updates(bot, 0, crawled))
            try:
                await bot.crawl_tick()
            finally:
                crawled.set()
                try:
                    log.info("answered %d messages during the crawl", await answering or 0)
                except Exception:
                    log.exception("answering during the crawl failed")

        today = datetime.now(CAIRO)
        if not quiet and today.hour >= 8:
            await bot.morning_digest()        # alerts held overnight (none: nothing is sent)
        if not quiet and today.hour >= 20 and meta_get(bot.db, "digest_day") != today.strftime("%Y-%m-%d"):
            await bot.daily_digest(None)
            meta_set(bot.db, "digest_day", today.strftime("%Y-%m-%d"))
        if not quiet and today.weekday() == 4 and today.hour >= 20:     # Friday evening
            await bot.weekly_report()

        # save the shared copy now: if anything cuts the run short later, the crawl isn't lost
        pushed = False
        if sync.enabled() and sync.push_due(bot.db):
            try:
                pushed = sync.push(bot.db, "cloud")
            except Exception:
                log.exception("sync push failed")   # tried again at the end

        if not quiet and served:
            await send_waiting(bot, max(0.0, min(300, started + (script_seconds or 660) - 45 - time.time())))
        elif not quiet:
            if script_seconds:   # keep 45 s for closing down inside the time GitHub gives the run
                poll_seconds = max(0.0, min(poll_seconds, started + script_seconds - 45 - time.time()))
            n = await pump_updates(bot, poll_seconds)
            log.info("answered %d messages while polling (%.0f s)", n, poll_seconds)
    finally:
        if not locals().get("pushed") and sync.enabled() and sync.push_due(bot.db, locals().get("served") is not None):
            try:
                sync.push(bot.db, "cloud")
            except Exception:
                log.exception("sync push failed")
        await app.shutdown()
        await bot.http.aclose()
        bot.db.con.commit()
        bot.db.con.close()


if __name__ == "__main__":
    asyncio.run(main())
