"""Dream 2000 (dream2000.com), an Egyptian electronics and appliances store.

It runs on Shopify, whose public catalog feed /products.json lists every product
with its variants, price and "compare at" price, 250 per page. robots.txt allows it.
"""
from __future__ import annotations

import json

from .amazon import guess_brand
from .base import looks_like_phone, Product, Store

BASE = "https://dream2000.com"
PAGES = 30   # the catalog is over 5,000 products (Dec 2026); pages past the end come back empty


class Dream2000(Store):
    """Also the base for other Shopify stores: set base_url, pages, and override skip / variant_title."""
    name = "dream2000"
    label = "Dream 2000"
    base_url = BASE
    pages = PAGES
    # read on every crawl before the rotation, so phones never wait behind 5,000 other products
    priority_collections = ["mobiles"]
    min_delay = 8.0
    max_delay = 12.0
    min_interval = 3 * 3600   # one full pass every 3 hours is plenty for this catalog

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"

    def owns(self, url: str) -> bool:
        return self.base_url.split("//", 1)[1] in url

    async def plan(self) -> list[tuple[str, int]]:
        return [(str(n), 1) for n in range(1, self.pages + 1)]

    def priority(self) -> list[tuple[str, int]]:
        return [(f"c:{h}", 8) for h in self.priority_collections]

    async def crawl(self, target: str, pages: int) -> list[Product]:
        if target.startswith("c:"):                  # a whole collection: /collections/<handle>/products.json
            out: list[Product] = []
            for n in range(1, pages + 1):
                text = await self._get(f"{self.base_url}/collections/{target[2:]}/products.json?limit=250&page={n}")
                got = self.parse_feed(text, phone_hint=target[2:] in ("mobiles", "smartphones"))
                out += got
                try:
                    if len(json.loads(text).get("products", [])) < 250:
                        break
                except ValueError:
                    break
            return out
        return self.parse_feed(await self._get(f"{self.base_url}/products.json?limit=250&page={target}"))

    def skip(self, item: dict) -> bool:
        return False

    def variant_title(self, item: dict, variant: dict) -> str:
        v = variant.get("title")
        return f" - {v}" if v and v != "Default Title" else ""

    def kind_name(self, kind: str) -> str:
        return kind

    def is_phone_type(self, kind: str) -> bool:
        k = kind.lower()
        return ("mobile" in k or "موبايل" in kind) and "accessor" not in k

    def parse_feed(self, text: str, phone_hint: bool = False) -> list[Product]:
        try:
            items = json.loads(text).get("products", [])
        except ValueError:
            return []
        out = []
        for it in items:
            if self.skip(it):
                continue
            kind = (it.get("product_type") or "").strip()
            tags = [t.split(":", 1)[1] for t in it.get("tags") or [] if t.startswith("collection:")]
            generic = {"appliances", "large-home-appliances", "small-home-appliances", "new-arrivals", "offers",
                       "best-sellers", "all", "sale"}
            kind = kind or next((t for t in tags if t not in generic), "") or (tags[0] if tags else "")
            phone_tag = phone_hint or any(("mobile" in t or "smartphone" in t) and "accessor" not in t for t in tags)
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
                title = it.get("title", "") + self.variant_title(it, v)
                out.append(Product(
                    store=self.name, sku=str(v.get("id")), title=title, price=price,
                    list_price=was if was > price else None,
                    url=f"{self.base_url}/products/{it.get('handle')}?variant={v.get('id')}",
                    image=img, brand=guess_brand(title) or (it.get("vendor") or None),
                    category="mobiles" if phone_tag and looks_like_phone(title, price, 1000) or
                             self.is_phone_type(kind) else (self.kind_name(kind).replace("-", " ") or None),
                ))
        return out

    async def fetch(self, url: str) -> Product | None:
        """A pasted product link: '/products/<handle>?variant=<id>' (or /en/products/...)."""
        import re
        m = re.search(r"/products/([^/?#]+)", url)
        if not m:
            return None
        variant = re.search(r"variant=(\d+)", url)
        data = json.loads(await self._get(f"{self.base_url}/products/{m.group(1)}.json"))
        found = self.parse_feed(json.dumps({"products": [data.get("product", {})]}))
        if variant:
            found = [p for p in found if p.sku == variant.group(1)] or found
        return min(found, key=lambda p: p.price) if found else None
