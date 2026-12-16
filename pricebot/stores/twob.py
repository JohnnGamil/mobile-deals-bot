"""2B (2b.com.eg): phones, tablets, computers, TVs, home appliances, audio, gaming.

robots.txt keeps clean category pages crawlable and allows pagination (?p=N) when it is the
only parameter; filters, sorting and search (catalogsearch) are disallowed and never used.
A category page lists 45 products with the final price, the "was" price and the product id.
How many pages a section has is not printed, so it is learnt while reading: a page with a
"next" link makes the plan a few pages longer.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from .amazon import guess_brand
from .base import Product, Store, looks_like_phone

BASE = "https://2b.com.eg"
PHONES = "/ar/mobile-and-tablet/mobiles.html"
SECTIONS = ["/ar/mobile-and-tablet.html", "/ar/computers.html", "/ar/televisions.html", "/ar/home-appliances.html",
            "/ar/audio.html", "/ar/electronics.html", "/ar/gaming.html"]
MAX_PAGES = 80
_LD = re.compile(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', re.S)


class TwoB(Store):
    name = "twob"
    label = "2B"
    min_delay = 4.0
    max_delay = 8.0

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"
        self._last: dict[str, int] = {}     # section -> pages known so far

    def owns(self, url: str) -> bool:
        return "2b.com.eg" in url

    async def search(self, query: str) -> list[Product]:
        return []

    def priority(self) -> list[tuple[str, int]]:
        return [(PHONES, 2)]

    async def plan(self) -> list[tuple[str, int]]:
        out = []
        for sec in SECTIONS:
            out += [(sec if i == 1 else f"{sec}?p={i}", 1) for i in range(1, self._last.get(sec, 3) + 1)]
        return out

    async def crawl(self, target: str, pages: int) -> list[Product]:
        path, _, q = target.partition("?p=")
        start = int(q) if q.isdigit() else 1
        out = []
        for page in range(start, start + pages):
            html = await self._get(BASE + (path if page == 1 else f"{path}?p={page}"))
            got = self.parse_listing(html, phones=path.startswith("/ar/mobile-and-tablet/mobiles"))
            out += got
            has_next = "pages-item-next" in html
            if path in SECTIONS and has_next and page >= self._last.get(path, 3):
                self._last[path] = min(page + 5, MAX_PAGES)     # there is more: read further next time
            if not has_next or not got:
                if path in SECTIONS:
                    self._last[path] = page
                break
        return out

    def parse_listing(self, html: str, phones: bool = False) -> list[Product]:
        soup = BeautifulSoup(html, "lxml")
        out = []
        for it in soup.select("li.product-item, div.product-item"):
            a = it.select_one("a.product-item-link")
            final = it.select_one('[data-price-type="finalPrice"]')
            if not a or not final or not a.get("href"):
                continue
            try:
                price = float(final.get("data-price-amount") or 0)
            except ValueError:
                continue
            if price <= 0:
                continue
            sold_out = bool(it.select_one(".stock.unavailable, .out-of-stock"))
            old = it.select_one('[data-price-type="oldPrice"]')
            try:
                list_price = float(old.get("data-price-amount")) if old else None
            except (TypeError, ValueError):
                list_price = None
            pid = it.select_one("[data-product-id]")
            img = it.select_one("img.product-image-photo")
            title = a.get_text(" ", strip=True)
            title = re.sub(r"^حجز مسبق\s+", "", title)        # "pre-order" is not part of the name
            out.append(Product(
                store=self.name, sku=(pid.get("data-product-id") if pid else None) or a["href"], title=title,
                price=price, url=a["href"].split("?", 1)[0],
                list_price=list_price if list_price and list_price > price else None,
                image=img.get("src") if img else None, brand=guess_brand(title),
                category="mobiles" if (phones and price >= 1500) or looks_like_phone(title, price) else None,
                in_stock=not sold_out,
            ))
        return out

    async def fetch(self, url: str) -> Product | None:
        url = url.split("?", 1)[0]
        return self.parse_product(await self._get(url), url)

    def parse_product(self, html: str, url: str) -> Product | None:
        """A product page: the price box carries the same data-price-type attributes, with JSON-LD as a fallback."""
        soup = BeautifulSoup(html, "lxml")
        name = soup.select_one("h1.page-title, h1")
        box = soup.select_one(".product-info-main") or soup
        final = box.select_one('[data-price-type="finalPrice"]')
        old = box.select_one('[data-price-type="oldPrice"]')
        title = name.get_text(" ", strip=True) if name else ""
        price = None
        if final:
            try:
                price = float(final.get("data-price-amount") or 0) or None
            except ValueError:
                price = None
        in_stock = not soup.select_one(".product-info-main .stock.unavailable")
        if price is None:
            for m in _LD.finditer(html):
                try:
                    data = json.loads(m.group(1))
                except ValueError:
                    continue
                if isinstance(data, dict) and data.get("@type") == "Product":
                    offer = data.get("offers") or {}
                    offer = offer[0] if isinstance(offer, list) and offer else offer
                    try:
                        price = float(offer.get("price") or 0) or None
                    except (TypeError, ValueError, AttributeError):
                        price = None
                    title = title or data.get("name") or ""
                    break
        if not price or not title:
            return None
        try:
            was = float(old.get("data-price-amount")) if old else None
        except (TypeError, ValueError):
            was = None
        img = soup.select_one('meta[property="og:image"]')
        sku = soup.select_one("[data-product-id]")
        return Product(
            store=self.name, sku=(sku.get("data-product-id") if sku else None) or url, title=title, price=price,
            url=url, list_price=was if was and was > price else None,
            image=img.get("content") if img else None, brand=guess_brand(title),
            category="mobiles" if looks_like_phone(title, price) else None, in_stock=in_stock,
        )
