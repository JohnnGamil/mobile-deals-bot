"""Dream 2000 (dream2000.com), an Egyptian electronics and appliances store.

It runs on Shopify, whose public catalog feed /products.json lists every product
with its variants, price and "compare at" price, 250 per page. robots.txt allows it.
"""
from __future__ import annotations

import json

from .amazon import guess_brand
from .base import looks_like_phone, Product, Store

BASE = "https://dream2000.com"
PAGES = 20   # the catalog is a few thousand products; pages past the end come back empty


class Dream2000(Store):
    name = "dream2000"
    label = "Dream 2000"
    min_delay = 8.0
    max_delay = 12.0
    min_interval = 3 * 3600   # one full pass every 3 hours is plenty for this catalog

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"

    def owns(self, url: str) -> bool:
        return "dream2000.com" in url

    async def plan(self) -> list[tuple[str, int]]:
        return [(str(n), 1) for n in range(1, PAGES + 1)]

    async def crawl(self, target: str, pages: int) -> list[Product]:
        return self.parse_feed(await self._get(f"{BASE}/products.json?limit=250&page={target}"))

    def parse_feed(self, text: str) -> list[Product]:
        try:
            items = json.loads(text).get("products", [])
        except ValueError:
            return []
        out = []
        for it in items:
            kind = (it.get("product_type") or "").strip()
            tags = [t.split(":", 1)[1] for t in it.get("tags") or [] if t.startswith("collection:")]
            generic = {"appliances", "large-home-appliances", "small-home-appliances", "new-arrivals", "offers",
                       "best-sellers", "all", "sale"}
            kind = kind or next((t for t in tags if t not in generic), "") or (tags[0] if tags else "")
            phone_tag = any(("mobile" in t or "smartphone" in t) and "accessor" not in t for t in tags)
            img = (it.get("images") or [{}])[0].get("src") if it.get("images") else None
            for v in it.get("variants", []):
                if not v.get("available", True):
                    continue
                try:
                    price = float(v.get("price") or 0)
                    was = float(v.get("compare_at_price") or 0)
                except ValueError:
                    continue
                if price <= 0 or price >= 999_999 or not v.get("available", True):   # placeholders, sold out
                    continue
                title = it.get("title", "")
                if v.get("title") and v["title"] != "Default Title":
                    title = f"{title} - {v['title']}"
                out.append(Product(
                    store=self.name, sku=str(v.get("id")), title=title, price=price,
                    list_price=was if was > price else None,
                    url=f"{BASE}/products/{it.get('handle')}?variant={v.get('id')}",
                    image=img, brand=guess_brand(title) or (it.get("vendor") or None),
                    category="mobiles" if phone_tag and looks_like_phone(title, price, 1000) or
                             ("mobile" in kind.lower() or "موبايل" in kind) and "accessor" not in kind.lower()
                             else (kind.replace("-", " ") or None),
                ))
        return out

    async def fetch(self, url: str) -> Product | None:
        return None
