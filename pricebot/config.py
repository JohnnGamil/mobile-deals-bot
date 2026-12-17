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


# What the bot crawls. Every run does each store's "always" targets (phones, flash
# sales), then continues the store's rotation from where the last run stopped, until
# the store's time budget is used. Over a few hours every section of every store is
# visited, and phones are refreshed on every run.
#  - jumia: listing paths (Jumia's robots.txt allows them; no search, no sort)
#  - noon: Pricena category paths (noon's own site refuses bots)
#  - amazon: search phrases
#  - btech / dream2000: their own lists (sitemap / catalog pages), see the store files
#  "path|N" means page N only.
JUMIA_SECTIONS = ["/ar/phones-tablets/", "/ar/electronics/", "/ar/computing/", "/ar/home-office-appliances/",
                  "/ar/video-games/", "/ar/health-beauty/", "/ar/home-office/", "/ar/sporting-goods/",
                  "/ar/baby-products/", "/ar/toys-games/", "/ar/automobile/", "/ar/groceries/",
                  "/ar/category-fashion-by-jumia/", "/ar/household-cleaning/", "/ar/cooking-oil/", "/ar/beverages/"]
JUMIA_PAGES = 25
PRICENA_SECTIONS = [
    "/en/mobile-tablets/tablets-e-readers", "/en/mobile-tablets/wearables", "/en/mobile-tablets/mobile-tablets-accessories",
    "/en/computers/laptops", "/en/computers/monitors", "/en/computers/desktop-all-in-one-computers",
    "/en/computers/hard-drives-storage", "/en/computers/networking-wireless", "/en/computers/printers-inks",
    "/en/computers/mice-keyboards-other-input-devices", "/en/computers/computer-parts",
    "/en/tv-video/tv", "/en/tv-video/home-theater", "/en/tv-video/projectors-screens",
    "/en/audio/headphones-speakers", "/en/audio/home-audio",
    "/en/cameras/digital-cameras", "/en/cameras/drones", "/en/cameras/camcorders",
    "/en/video-games-consoles/consoles", "/en/video-games-consoles/video-games-accessories",
    "/en/home-appliances/kitchen-appliances", "/en/home-appliances/climate-control",
    "/en/home-appliances/washers-and-dryers", "/en/home-appliances/vacuum-cleaners", "/en/home-appliances/garment-care",
    "/en/home-appliances/power-tools", "/en/personal-care/personal-care-men", "/en/personal-care/personal-care-for-women",
    "/en/watches/mens-watches", "/en/watches/womens-watches",
]
PRICENA_PAGES = 5
AMAZON_QUERIES = [
    "هاتف شاومي ريدمي", "ايفون", "هاتف اوبو", "هاتف ريلمي", "هاتف انفينكس", "هاتف هونر", "هاتف فيفو",
    "لابتوب", "تابلت", "شاشة تلفزيون سمارت", "سماعات بلوتوث", "ساعة ذكية", "بلايستيشن 5", "قلاية هوائية",
    "خلاط", "مكنسة كهربائية", "غسالة", "ثلاجة", "تكييف", "ميكروويف", "ماكينة حلاقة", "باور بانك",
    "شاشة كمبيوتر", "هارد ديسك SSD", "راوتر", "طابعة", "كاميرا", "عطر رجالي", "مكواة",
    "زيت عباد الشمس", "زيت زيتون", "مناديل", "مسحوق غسيل", "منظف", "حفاضات", "شامبو", "كريم بشرة", "قهوة",
    "شاي", "مكرونة", "أرز", "سكر", "شيكولاتة", "حليب", "مياه معدنية", "عطر حريمي", "مزيل عرق", "معجون اسنان",
    "طقم حلل", "مرتبة", "كرسي مكتب", "حذاء رياضي", "شنطة ظهر", "العاب اطفال", "زيت موتور", "طعام قطط",
]


def _page_major(paths: list[str], pages: int) -> list[tuple[str, int]]:
    """page 1 of every section, then page 2 of every section, ... so every section's top is fresh first."""
    return [(f"{p}|{n}", 1) for n in range(1, pages + 1) for p in paths]


CRAWL_PLAN: dict[str, dict[str, list[tuple[str, int]]]] = {
    "jumia": {
        # 8 pages of phones every crawl: with 4, phones past the most popular waited for the rotation (~a day old)
        "always": [("/ar/mobile-phones/", 8), ("/ar/mobile-phones/samsung/", 2), ("/ar/flash-sales/", 2)],
        "rotate": _page_major(JUMIA_SECTIONS, JUMIA_PAGES),
    },
    "noon": {
        "always": [("/en/mobile-tablets/mobile-phones", 6), ("/en/mobile-tablets/mobile-phones/brand/samsung", 2)],
        "rotate": _page_major(PRICENA_SECTIONS, PRICENA_PAGES),
    },
    "amazon": {
        "always": [("هاتف سامسونج جالاكسي", 2)],
        "rotate": [(q, 1) for q in AMAZON_QUERIES],
    },
    "btech": {"always": [("/ar/c/mobiles-tablets/mobile-phones/smartphones", 1)], "rotate": []},   # rest from sitemap
    "dream2000": {"always": [], "rotate": []},                                                     # catalog pages
    "vodafone": {"always": [], "rotate": []},
    "alsheikh": {"always": [], "rotate": []},
    "mobilaty": {"always": [], "rotate": []},
    "twob": {"always": [], "rotate": []},
    "orange": {"always": [], "rotate": []},
    "raya": {"always": [], "rotate": []},                                                            # category pages
    "tradeline": {"always": [], "rotate": []},                                                       # catalog pages
    "kimo": {"always": [], "rotate": []},
    "xprs": {"always": [], "rotate": []},                                                            # catalog pages                                                          # category pages                                                      # category pages                                                      # catalog pages                                                      # product pages
    "phones7": {"always": [("/en/eg/prices/", 3)], "rotate": []},                                  # hourly, see store
}
# kept for older code paths and tests: the flat list of "always" targets
DEFAULT_CRAWL = [(s, t, n) for s, plan in CRAWL_PLAN.items() for t, n in plan["always"]]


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
    # the Mini App (webapp/): its public https address once published, and where data.json is written
    webapp_url: str = field(default_factory=lambda: os.getenv("WEBAPP_URL", ""))
    webapp_dir: str = field(default_factory=lambda: os.getenv("WEBAPP_DIR", "webapp"))
    channel_min_drop: float = field(default_factory=lambda: float(os.getenv("CHANNEL_MIN_DROP", "25")))
    amazon_tag: str = field(default_factory=lambda: os.getenv("AMAZON_TAG", ""))
    plan: dict = field(default_factory=lambda: CRAWL_PLAN)
    # seconds each store may spend per run (stores run side by side)
    store_budget: int = field(default_factory=lambda: int(os.getenv("STORE_BUDGET", "420")))
    # non-phone products: alert only from this drop and this price up (avoid cheap noise)
    other_min_drop: float = field(default_factory=lambda: float(os.getenv("OTHER_MIN_DROP", "25")))
    other_min_price: float = field(default_factory=lambda: float(os.getenv("OTHER_MIN_PRICE", "400")))
