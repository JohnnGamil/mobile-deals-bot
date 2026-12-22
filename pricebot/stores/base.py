"""Shared types and helpers for store adapters."""
from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from dataclasses import dataclass

import httpx

log = logging.getLogger(__name__)

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")

PHONE_WORDS = re.compile(
    r"هاتف|موبايل|جوال|تليفون|ايفون|آيفون|iphone|galaxy|جالاكسي|جلاكسي|smartphone|mobile phone|redmi|ريدمي",
    re.I)
ACCESSORY_WORDS = re.compile(
    r"جراب|كفر|غطاء|واقي|حافظة|شاحن|كابل|سماع|ستاند|حامل|لاصق|اسكرينة|شاشة حماية|قلم|بطارية متنقلة|باور بانك|"
    r"case|cover|charger|cable|protector|holder|stand|earbuds|headphone|power bank|adapter|watch|ساعة|تابلت|tablet|tab\b|"
    r"وحدة تحكم|ذراع|يد تحكم|controller|gamepad|عدسة|lens|جيمبال|gimbal|ريزر|razer|كيشي|kishi",
    re.I)


@dataclass
class Product:
    store: str          # "amazon" | "jumia" | "noon"
    sku: str            # store-specific id (ASIN, SKU...)
    title: str
    price: float        # current price in EGP
    url: str
    list_price: float | None = None   # the "was" price the store shows, if any
    image: str | None = None
    seller: str | None = None
    brand: str | None = None
    category: str | None = None       # "mobiles" when we know it's a phone
    coupon: str | None = None         # coupon / promo text shown by the store
    coupon_price: float | None = None # price after the coupon, when we can compute it
    peers: list | None = None         # [(store name, price)] other shops' prices for the same phone, when the source lists them
    installment: str | None = None    # "provider|months": interest-free plan the store shows for this product
    in_stock: bool = True             # False: the store shows it but you can't buy it now (a pasted link)

    @property
    def key(self) -> str:
        return f"{self.store}:{self.sku}"

    @property
    def best_price(self) -> float:
        return self.coupon_price if self.coupon_price and self.coupon_price < self.price else self.price


class StoreUnavailable(Exception):
    """Raised when a store has no data source configured."""


class StoreBlocked(Exception):
    """The store answered with a bot challenge: back off, never try to solve it."""


def parse_price(text: str | None) -> float | None:
    """'‏114,880.00 جنيه' -> 114880.0"""
    if not text:
        return None
    t = text.translate(_ARABIC_DIGITS)
    m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def looks_like_phone(title: str, price: float, min_price: float = 1500) -> bool:
    # accessories name themselves first ("جراب لهاتف سامسونج..."), while phones
    # often mention a charger later ("هاتف ... مع شاحن"), so only the start counts
    head = title[:28]
    return price >= min_price and bool(PHONE_WORDS.search(title)) and not ACCESSORY_WORDS.search(head)


class Store:
    name: str = "base"
    label: str = "Base"
    user_agent: str = BROWSER_UA
    min_delay: float = 4.0     # polite pause between requests to the same store
    max_delay: float = 9.0
    block_cooldown: int = 3 * 3600

    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self._lock = asyncio.Lock()
        self.blocked_until = 0.0
        self.block_streak = 0      # refusals in a row: each one doubles the pause (3 h, 6 h, 12 h, then 24 h)
        self.on_block = None       # set by the scanner: (blocked_until, streak) -> saved at once

    @property
    def blocked(self) -> bool:
        return time.time() < self.blocked_until

    def headers(self) -> dict:
        return {
            "User-Agent": self.user_agent,
            "Accept-Language": "ar-EG,ar;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

    def is_challenge(self, r: httpx.Response) -> bool:
        return False

    async def _get(self, url: str, extra_headers: dict | None = None) -> str:
        if self.blocked:
            raise StoreBlocked(self.label)
        async with self._lock:
            # the polite pause between two requests to the same store comes BEFORE the next request, so the
            # store sees exactly the same spacing but whoever pasted a link doesn't wait 10-20 s for nothing
            wait = getattr(self, "_next_ok", 0.0) - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                r = await self.client.get(url, headers={**self.headers(), **(extra_headers or {})},
                                          follow_redirects=True, timeout=30)
            finally:
                self._next_ok = time.monotonic() + random.uniform(self.min_delay, self.max_delay)
        if r.status_code in (403, 429, 503) or self.is_challenge(r):
            if self.blocked:                   # another request in flight already got the refusal
                raise StoreBlocked(self.label)
            self.block_streak += 1
            pause = self.block_cooldown * 2 ** min(self.block_streak - 1, 3)
            wait = r.headers.get("Retry-After", "")
            if wait.isdigit():                 # the store said how long: never come back sooner
                pause = max(pause, min(int(wait), 7 * 86400))
            self.blocked_until = time.time() + pause
            log.warning("%s is blocking us (HTTP %s, %d in a row): pausing it for %d min",
                        self.label, r.status_code, self.block_streak, pause // 60)
            if self.on_block:
                self.on_block(self.blocked_until, self.block_streak)
            raise StoreBlocked(self.label)
        self.last_url = str(getattr(r, "url", url))   # where the store sent us (a sold-out page may redirect)
        if self.block_streak and r.status_code < 400:      # it answers again: back to the short pause
            self.block_streak = 0
            if self.on_block:
                self.on_block(0.0, 0)
        r.raise_for_status()
        return r.text

    def owns(self, url: str) -> bool:
        raise NotImplementedError

    async def search(self, query: str) -> list[Product]:
        raise NotImplementedError

    async def crawl(self, target: str, pages: int) -> list[Product]:
        """Crawl a category/listing target. Store-specific meaning of `target`."""
        return []

    async def plan(self) -> list[tuple[str, int]]:
        """Extra rotation targets the store finds by itself (sitemaps, catalog pages)."""
        return []

    async def fetch(self, url: str) -> Product | None:
        raise NotImplementedError

    async def fetch_versions(self, url: str) -> list[Product]:
        """Every version (storage, colour) on a product page; stores whose pages hold several override it."""
        p = await self.fetch(url)
        return [p] if p is not None else []

    def affiliate_url(self, product: Product) -> str:
        from ..links import shop      # Jumia links carry the owner's Jumia Force code
        return shop(product)


try:  # lxml is faster; phones (Termux) may not have it, html.parser works too
    import lxml  # noqa: F401
    PARSER = "lxml"
except ImportError:
    PARSER = "html.parser"
