"""One scheduled run, for GitHub Actions (python -m pricebot.cloud).

Each run (every 15 minutes):
  1. answers the Telegram messages that arrived since the last run,
  2. crawls all phones and sends deal / coupon alerts,
  3. checks products tracked by link (every WATCH_MINUTES),
  4. sends the daily digest after 20:00 Cairo time (once a day),
  5. keeps answering Telegram messages for POLL_SECONDS, then exits.

State (prices, users, the Telegram update offset) lives in the SQLite file,
which the workflow keeps between runs with actions/cache.
"""
from __future__ import annotations

import asyncio
import json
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
    """Fetch and handle Telegram updates for `seconds` (0 = just the pending ones), or until the event is set."""
    app, db = bot.app, bot.db
    handled = 0
    deadline = time.time() + seconds
    while True:
        if until is not None:
            if until.is_set():
                return handled
            deadline = time.time() + 10           # short polls: the crawl may be done any moment
        offset = int(meta_get(db, "update_offset", "0") or 0)
        left = deadline - time.time()
        try:
            updates = await app.bot.get_updates(offset=offset or None, timeout=int(max(0, min(25, left))),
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
        if until is None and time.time() >= deadline:
            return handled


async def main() -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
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
    try:
        bot.scanner.last_run = json.loads(meta_get(bot.db, "last_run", "{}") or "{}")
    except ValueError:
        pass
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
    try:
        await app.bot.delete_webhook()
        if meta_get(bot.db, "menu_set") != "2":
            await bot._set_menu(app)
            meta_set(bot.db, "menu_set", "2")

        if quiet:
            log.info("the laptop is on: crawling only, no Telegram polling or messages from this run")
        else:
            n = await pump_updates(bot, 0)
            log.info("answered %d waiting messages", n)

        if quiet:
            bot.scanner.quiet = True
            await bot.sync_job()
            await bot.scanner.crawl_all()
            await bot.sync_job()
        else:
            # the crawl takes about 10 minutes: people are answered meanwhile, not after it
            crawled = asyncio.Event()
            answering = asyncio.create_task(pump_updates(bot, 0, crawled))
            try:
                await bot.crawl_job(None)
            finally:
                crawled.set()
                try:
                    log.info("answered %d messages during the crawl", await answering)
                except Exception:
                    log.exception("answering during the crawl failed")
        if bot.scanner.last_run:
            meta_set(bot.db, "last_run", json.dumps(bot.scanner.last_run))

        if not quiet and time.time() - float(meta_get(bot.db, "last_watch", "0") or 0) >= cfg.watch_minutes * 60:
            await bot.scanner.scan_watches()
            meta_set(bot.db, "last_watch", time.time())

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

        if not quiet:
            if script_seconds:   # keep 45 s for closing down inside the time GitHub gives the run
                poll_seconds = max(0.0, min(poll_seconds, started + script_seconds - 45 - time.time()))
            n = await pump_updates(bot, poll_seconds)
            log.info("answered %d messages while polling (%.0f s)", n, poll_seconds)
    finally:
        if not locals().get("pushed") and sync.enabled() and sync.push_due(bot.db):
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
