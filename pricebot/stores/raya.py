"""Raya Shop (rayashop.com): phones, laptops, TVs and home appliances, from Raya and sellers on its marketplace.

robots.txt keeps category pages open (only account, cart, checkout, /api/ and payments are closed), so the bot
reads the same category pages a visitor opens: /ar/<category>?page=N, 20 products each. The page carries its
data in Nuxt's __NUXT_DATA__ block (a flat list whose items point at each other by index): every product has
its name, final price, stock status and Raya's own installment plans ("تقسيطي").

Two things the bot deliberately ignores:
  * the "regular" price: it is always the final price x 1.25, not a price the product was ever sold at, so a
    "-20%" from it would be a fake discount;
  * installment plans that carry interest: only a 0% plan is a "بدون فوايد" offer.
"""
from __future__ import annotations

import json
import re

from .. import installments
from .amazon import guess_brand
from .base import Product, Store, looks_like_phone

BASE = "https://www.rayashop.com"
PHONES = "smartphones"
SECTIONS = ["smartphones", "tablets", "laptops", "tvs", "refrigerators", "freezers", "washing-machines",
            "dishwashers", "air-conditioners", "cookers", "microwaves", "water-heaters", "vacuum-cleaners",
            "water-dispensers", "fans", "small-appliances", "kitchen-appliances", "headphones-earbuds",
            "smart-watches", "monitors", "printers", "desktops", "gaming", "mobile-accessories"]
MAX_PAGES = 60
_DATA = re.compile(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', re.S)
_WRAPPERS = {"Reactive", "ShallowReactive", "Ref", "ShallowRef", "EmptyRef", "EmptyShallowRef", "NuxtError"}


def nuxt_data(html: str):
    """Rebuild the page's data from Nuxt's flat list (each object's values are indexes into the list)."""
    m = _DATA.search(html or "")
    if not m:
        return None
    try:
        arr = json.loads(m.group(1))
    except ValueError:
        return None
    memo: dict[int, object] = {}

    def at(i):
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(arr):
            return i
        if i in memo:
            return memo[i]
        v = arr[i]
        if isinstance(v, list):
            if v and isinstance(v[0], str) and v[0] in _WRAPPERS:
                memo[i] = None
                out = at(v[1]) if len(v) > 1 else None
            elif v and isinstance(v[0], str) and v[0] in ("Set", "Map", "Date", "RegExp"):
                out = None
            else:
                out = []
                memo[i] = out
                out.extend(at(x) for x in v)
                return out
        elif isinstance(v, dict):
            out = {}
            memo[i] = out
            for k, x in v.items():
                out[k] = at(x)
            return out
        else:
            out = v
        memo[i] = out
        return out

    return at(0)


def _walk(o, hit, seen=None):
    seen = set() if seen is None else seen
    if isinstance(o, dict):
        if id(o) in seen:
            return
        seen.add(id(o))
        if hit(o):
            yield o
            return
        for v in o.values():
            yield from _walk(v, hit, seen)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v, hit, seen)


def zero_interest_plan(inst) -> tuple | None:
    """Raya's own plans ("تقسيطي"): only those with no interest and no down payment count."""
    months = []
    for method in (inst or {}).get("installment_data") or []:
        for p in method.get("plans") or []:
            try:
                if float(p.get("interest") or 0) == 0 and float(p.get("down_payment") or 0) == 0 and int(p["months"]) > 0:
                    months.append(int(p["months"]))
            except (KeyError, TypeError, ValueError):
                continue
    if not months:
        return None
    return ("تقسيطي من راية", max(months), tuple(sorted(set(months))), ())


class Raya(Store):
    name = "raya"
    label = "Raya Shop"
    min_delay = 8.0
    max_delay = 14.0
    min_interval = 3 * 3600

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"
        self._pages: dict[str, int] = {}     # section -> pages it has, learnt from the page itself

    def owns(self, url: str) -> bool:
        return "rayashop.com" in url

    async def search(self, query: str) -> list[Product]:
        return []

    def priority(self) -> list[tuple[str, int]]:
        return [(PHONES, self._pages.get(PHONES, 17))]

    async def plan(self) -> list[tuple[str, int]]:
        out = []
        for sec in SECTIONS[1:]:
            # a section's size is learnt from its first page: until then, read only that page (no 404 guesses)
            out += [(f"{sec}?page={n}", 1) for n in range(1, min(self._pages.get(sec, 1), MAX_PAGES) + 1)]
        return out

    async def crawl(self, target: str, pages: int) -> list[Product]:
        sec, _, q = target.partition("?page=")
        start = int(q) if q.isdigit() else 1
        out: list[Product] = []
        for n in range(start, start + pages):
            html = await self._get(f"{BASE}/ar/{sec}" + (f"?page={n}" if n > 1 else ""))
            got, total = self.parse_listing(html, phones=sec == PHONES)
            if total:
                self._pages[sec] = min(total, MAX_PAGES)
            out += got
            if not got or (total and n >= total):
                break
        return out

    def parse_listing(self, html: str, phones: bool = False) -> tuple[list[Product], int]:
        root = nuxt_data(html)
        if root is None:
            return [], 0
        total = 0
        for info in _walk(root, lambda o: "total_pages" in o and "current_page" in o):
            try:
                total = max(total, int(info["total_pages"]))
            except (TypeError, ValueError):
                pass
        out = []
        for it in _walk(root, lambda o: "url_key" in o and "price_range" in o and "name" in o):
            try:
                price = float(it["price_range"]["minimum_price"]["final_price"]["value"])
            except (KeyError, TypeError, ValueError):
                continue
            p = self._product(it, price, phones)
            if p:
                out.append(p)
        return out, total

    def _product(self, it: dict, price: float, phones: bool) -> Product | None:
        title = re.sub(r"\s+", " ", str(it.get("name") or "")).strip()
        key = it.get("url_key")
        if not title or not key or price <= 0 or price >= 9_999_999:
            return None
        if re.search(r"مستعمل|مجدد|refurbished|used", title, re.I):
            return None
        cats = [c.get("url_key") or "" for c in it.get("categories") or [] if isinstance(c, dict)]
        thumb = it.get("thumbnail")
        img = thumb.get("url") if isinstance(thumb, dict) else (thumb if isinstance(thumb, str) else None)
        is_phone = (phones or PHONES in cats) and price >= 1500 or looks_like_phone(title, price)
        cat_name = next((c.get("name") for c in it.get("categories") or [] if isinstance(c, dict)
                         and c.get("url_key") in SECTIONS), None)
        return Product(
            store=self.name, sku=str(it.get("sku") or key), title=title, price=price, url=f"{BASE}/ar/{key}",
            list_price=None,                 # Raya's "regular" price is always final x 1.25: not a real discount
            image=img if isinstance(img, str) and img.startswith("http") else None, brand=guess_brand(title),
            category="mobiles" if is_phone else cat_name,
            in_stock=str(it.get("stock_status") or "IN_STOCK").upper() == "IN_STOCK",
            installment=installments.encode(zero_interest_plan(it.get("installments"))),
        )

    async def fetch(self, url: str) -> Product | None:
        """A pasted product link: https://www.rayashop.com/ar/<url_key> (or /en/...)."""
        m = re.search(r"rayashop\.com/(?:ar|en)/([^/?#]+)", url)
        if not m:
            return None
        html = await self._get(f"{BASE}/ar/{m.group(1)}")
        root = nuxt_data(html)
        if root is None:
            return None
        for it in _walk(root, lambda o: o.get("url_key") == m.group(1) and "name" in o and "price" in o):
            try:
                price = float(it.get("price") or 0)
            except (TypeError, ValueError):
                continue
            return self._product(it, price, False)
        return None
