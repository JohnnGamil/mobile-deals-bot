"""B.TECH (btech.com), a large Egyptian electronics and appliances chain.

robots.txt allows category (/ar/c/...) and product (/ar/p/...) pages. Category
pages carry their first 20 products (best sellers first) as JSON inside the page,
with the price after the store's discount and the base price before it. The list
of categories comes from the store's own sitemap.
"""
from __future__ import annotations

import json
import re

from .amazon import guess_brand
from .base import Product, Store

BASE = "https://btech.com"
_PUSH = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', re.S)
_CAT = re.compile(r"<loc>(https://btech\.com/ar/c/[^<]+)</loc>")
MOBILE_L3 = {"smartphones", "feature-phones"}


def _flight(html: str) -> str:
    out = []
    for chunk in _PUSH.findall(html):
        try:
            out.append(json.loads('"' + chunk + '"'))
        except ValueError:
            continue
    return "".join(out)


def _object_at(text: str, start: int) -> dict | None:
    depth, in_str, esc = 0, False, False
    for j in range(start, len(text)):
        ch = text[j]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:j + 1])
                except ValueError:
                    return None
    return None


class BTech(Store):
    name = "btech"
    label = "B.TECH"
    min_delay = 2.0
    max_delay = 4.0

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"
        self._cats: list[str] = []

    def owns(self, url: str) -> bool:
        return "btech.com" in url

    async def plan(self) -> list[tuple[str, int]]:
        """Every leaf category from the sitemap (deepest paths only, parents repeat their children)."""
        if not self._cats:
            xml = await self._get(BASE + "/sitemap.xml")
            cats = sorted(set(_CAT.findall(xml)))
            self._cats = [c for c in cats if not any(o.startswith(c + "/") for o in cats)]
        return [(c.replace(BASE, ""), 1) for c in self._cats]

    async def crawl(self, target: str, pages: int) -> list[Product]:
        return self.parse_listing(await self._get(BASE + target))

    def parse_listing(self, html: str) -> list[Product]:
        text = _flight(html)
        i = text.find('{"pages":[{"items"')
        data = _object_at(text, i) if i >= 0 else None
        if not data:
            return []
        out = []
        for it in data["pages"][0].get("items", []):
            pr = it.get("price") or {}
            price = pr.get("final_price")
            slug = it.get("slug")
            if not (price and slug and it.get("sku")) or not it.get("is_in_stock", True):
                continue
            base = pr.get("base_price")
            cats = it.get("categories") or {}
            l2 = (cats.get("l2") or {}).get("name")
            l3 = (cats.get("l3") or {}).get("slug")
            name = it.get("name", "")
            no_coupon = pr.get("final_without_coupon")
            coupon = None
            if no_coupon and no_coupon > price:
                coupon = f"خصم كوبون من B.TECH ({no_coupon - price:,.0f} ج.م) محسوب في السعر"
            out.append(Product(
                store=self.name, sku=it["sku"], title=name, price=float(price),
                list_price=float(base) if base and base > price else None,
                url=f"{BASE}/ar/p/{slug}", image=None,
                brand=guess_brand(name) or it.get("brand"),
                category="mobiles" if l3 in MOBILE_L3 else (l2 or it.get("parent_category")),
                seller=it.get("seller_name"), coupon=coupon,
            ))
        return out

    async def fetch(self, url: str) -> Product | None:
        return None
