"""Dream 2000 (dream2000.com), an Egyptian electronics and appliances store.

It runs on Shopify, whose public catalog feed /products.json lists every product
with its variants, price and "compare at" price, 250 per page. robots.txt allows it.
"""
from __future__ import annotations

import asyncio
import json
import time

from .amazon import guess_brand
from .base import looks_like_phone, Product, Store, StoreBlocked

BASE = "https://dream2000.com"
# Dream 2000, Alsheikh, Tradeline and Kimo all run on Shopify, which counted our requests together: three of them
# answered 429 within an hour once they were read side by side. So all Shopify stores share one gate: one request
# at a time, at least SHOPIFY_GAP seconds apart, on top of each store's own pause.
SHOPIFY_GAP = 12.0   # 8 s still drew an occasional 429 from Dream 2000 and Alsheikh
# after hours without a request every one of these stores is due at once: all five answered 429 four minutes after the
# laptop woke on 24 December (a day off), and never in the week before. So the first requests go out more slowly.
SLOW_GAP, SLOW_FIRST = 25.0, 12
_gates: dict[int, asyncio.Lock] = {}
_last_shopify = [0.0]
_slow_left = [0]


def slow_start(last: float) -> None:
    """Called before a crawl with the time these stores were last read (by any process of ours)."""
    _slow_left[0] = SLOW_FIRST if time.time() - max(last, _last_shopify[0]) > 6 * 3600 else 0


def _shopify_gate() -> asyncio.Lock:
    loop = id(asyncio.get_running_loop())         # a lock belongs to one event loop (tests start several)
    if loop not in _gates:
        _gates.clear()
        _gates[loop] = asyncio.Lock()
    return _gates[loop]
PAGES = 30   # the catalog is over 5,000 products (Dec 2026); pages past the end come back empty


def parse_promo(page: str, store: str) -> list[dict]:
    import html as _html
    import re
    text = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", page)))
    out = []
    for m in re.finditer(r"(\d{1,2})\s*% OFF Get \1% off when you use discount code (.{0,120}?)\s([A-Z][A-Z0-9]{3,14}) Copy", text):
        terms = m.group(2).strip()
        terms = re.sub(r"Discount valid for (.+?) only", lambda t: "كاش وفيزا وماستركارد وفاليو بس"
                       if re.search(r"cash", t.group(1), re.I) else t.group(1), terms)
        out.append({"store": store, "code": m.group(3),
                    "details": f"خصم {m.group(1)}% على منتجات مختارة (مكتوب في صفحة المنتج) · {terms}".strip(" ·")})
    return out


class Dream2000(Store):
    """Also the base for other Shopify stores: set base_url, pages, and override skip / variant_title."""
    name = "dream2000"
    label = "Dream 2000"
    base_url = BASE
    pages = PAGES
    # read on every crawl before the rotation, so phones never wait behind 5,000 other products
    priority_collections = ["mobiles"]
    min_delay = 10.0
    max_delay = 15.0
    min_interval = 3 * 3600   # one full pass every 3 hours is plenty for this catalog

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"

    def owns(self, url: str) -> bool:
        return self.base_url.split("//", 1)[1] in url

    async def _get(self, url: str, extra_headers: dict | None = None) -> str:
        if self.blocked:
            raise StoreBlocked(self.label)
        async with _shopify_gate():
            gap = SLOW_GAP if _slow_left[0] > 0 else SHOPIFY_GAP
            _slow_left[0] -= 1
            wait = _last_shopify[0] + gap - time.time()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                return await super()._get(url, extra_headers)
            finally:
                _last_shopify[0] = time.time()

    async def plan(self) -> list[tuple[str, int]]:
        return [(str(n), 1) for n in range(1, self.pages + 1)]

    def priority(self) -> list[tuple[str, int]]:
        return [(f"c:{h}", 8) for h in self.priority_collections]

    async def crawl(self, target: str, pages: int) -> list[Product]:
        if target.startswith("c:"):                  # a whole collection: /collections/<handle>/products.json
            out: list[Product] = []
            for n in range(1, pages + 1):
                text = await self._get(f"{self.base_url}/collections/{target[2:]}/products.json?limit=250&page={n}")
                got = self.parse_feed(text, phone_hint=target[2:] in ("mobiles", "smartphones"), sold_out_too=True)
                out += got
                try:
                    if len(json.loads(text).get("products", [])) < 250:
                        break
                except ValueError:
                    break
            return out
        return self.parse_feed(await self._get(f"{self.base_url}/products.json?limit=250&page={target}"), sold_out_too=True)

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

    def parse_feed(self, text: str, phone_hint: bool = False, sold_out_too: bool = False) -> list[Product]:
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
                if not v.get("available", True) and not sold_out_too:
                    continue
                try:
                    price = float(v.get("price") or 0)
                    was = float(v.get("compare_at_price") or 0)
                except ValueError:
                    continue
                if price <= 0 or price >= 999_999:   # placeholders
                    continue
                if not v.get("available", True) and not sold_out_too:   # sold out
                    continue
                title = it.get("title", "") + self.variant_title(it, v)
                out.append(Product(
                    store=self.name, sku=str(v.get("id")), title=title, price=price,
                    list_price=was if was > price else None,
                    url=f"{self.base_url}/products/{it.get('handle')}?variant={v.get('id')}",
                    image=img, brand=guess_brand(title) or (it.get("vendor") or None),
                    in_stock=v.get("available", True) is not False,
                    category="mobiles" if phone_tag and looks_like_phone(title, price, 1000) or
                             self.is_phone_type(kind) else (self.kind_name(kind).replace("-", " ") or None),
                ))
        return out

    async def promo_codes(self, urls: list[str]) -> list[dict]:
        """The "X% OFF ... discount code CODE" block some product pages show (e.g. SAVE5)."""
        codes: dict[str, dict] = {}
        for url in urls:
            try:
                codes.update({c["code"]: c for c in parse_promo(await self._get(url), self.name)})
            except Exception:
                continue
        return list(codes.values())

    async def fetch(self, url: str) -> Product | None:
        """A pasted product link: '/products/<handle>?variant=<id>' (or /en/products/...)."""
        import re
        m = re.search(r"/products/([^/?#]+)", url)
        if not m:
            return None
        variant = re.search(r"variant=(\d+)", url)
        # products.js says which variants can be bought ("available"); products/<handle>.json does not
        data = json.loads(await self._get(f"{self.base_url}/products/{m.group(1)}.js"))
        item = {**data, "title": data.get("title", ""), "handle": data.get("handle", m.group(1)),
                "product_type": data.get("type", ""), "images": [{"src": i} for i in data.get("images") or []],
                "variants": [{**v, "price": f"{v.get('price', 0) / 100:.2f}",
                              "compare_at_price": f"{(v.get('compare_at_price') or 0) / 100:.2f}"}
                             for v in data.get("variants") or []]}
        found = self.parse_feed(json.dumps({"products": [item]}), sold_out_too=True)
        if variant:
            found = [p for p in found if p.sku == variant.group(1)] or found
        buyable = [p for p in found if p.in_stock]
        return min(buyable or found, key=lambda p: p.price) if found else None
