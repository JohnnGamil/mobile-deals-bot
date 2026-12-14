"""Settings, read from environment variables or a .env file next to the project."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def _list(name: str, default: str = "") -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


# What the bot crawls on its own, every CRAWL_MINUTES: (store, target, pages)
#  - jumia: listing paths (allowed by Jumia's robots.txt)
#  - amazon: search phrases; only results that look like phones are kept
DEFAULT_CRAWL = [
    ("jumia", "/ar/mobile-phones/", 10),
    ("jumia", "/ar/mobile-phones/samsung/", 5),
    ("jumia", "/ar/flash-sales/", 3),
    ("noon", "/en/mobile-tablets/mobile-phones", 8),            # noon prices via eg.pricena.com
    ("noon", "/en/mobile-tablets/mobile-phones/brand/samsung", 3),
    # noon + amazon prices via phones7.com: the only one of these that answers cloud servers
    ("phones7", "/en/eg/prices/", 3),   # small coverage (~20 noon/amazon prices), checked hourly
    ("amazon", "هاتف سامسونج جالاكسي", 3),
    ("amazon", "ايفون", 2),
    ("amazon", "هاتف شاومي ريدمي", 2),
    ("amazon", "هاتف اوبو", 1),
    ("amazon", "هاتف ريلمي", 1),
    ("amazon", "هاتف انفينكس", 1),
    ("amazon", "هاتف هونر", 1),
    ("amazon", "هاتف فيفو", 1),
]


@dataclass
class Config:
    bot_token: str = field(default_factory=lambda: os.getenv("BOT_TOKEN", ""))
    bot_contact: str = field(default_factory=lambda: os.getenv("BOT_CONTACT", "https://t.me/"))
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", "pricebot.db"))
    crawl: list = field(default_factory=lambda: list(DEFAULT_CRAWL))
    crawl_minutes: int = field(default_factory=lambda: int(os.getenv("CRAWL_MINUTES", "30")))
    watch_minutes: int = field(default_factory=lambda: int(os.getenv("WATCH_MINUTES", "60")))
    # brands that get alerts at a lower drop (e.g. Samsung at 15% when the default is 20%)
    favorite_brands: list[str] = field(default_factory=lambda: [b.lower() for b in _list("FAVORITE_BRANDS", "samsung")])
    favorite_bonus: int = field(default_factory=lambda: int(os.getenv("FAVORITE_BONUS", "5")))
    # new products with no history yet: alert only if the store's own discount is this big
    new_item_min_claimed: float = field(default_factory=lambda: float(os.getenv("NEW_ITEM_MIN_CLAIMED", "35")))
    # optional channel that receives the strongest deals
    channel_id: str = field(default_factory=lambda: os.getenv("CHANNEL_ID", ""))
    channel_min_drop: float = field(default_factory=lambda: float(os.getenv("CHANNEL_MIN_DROP", "25")))
    amazon_tag: str = field(default_factory=lambda: os.getenv("AMAZON_TAG", ""))
