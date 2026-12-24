import logging
import os
import sys

from .config import Config


def main() -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)    # four lines a minute saying the outbox was looked at
    os.environ.setdefault("DB_WAL", "1")                          # the crawl process writes while the bot answers
    cfg = Config()
    if not cfg.bot_token:
        sys.exit("BOT_TOKEN is missing: copy .env.example to .env and put your token from @BotFather")
    from .bot import PriceBot
    PriceBot(cfg).run()


if __name__ == "__main__":
    main()
