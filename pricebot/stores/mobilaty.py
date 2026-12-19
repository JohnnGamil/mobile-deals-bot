"""Mobilaty (mobilaty.com): a phone shop: phones, tablets, laptops, accessories.

robots.txt allows the category pages and their numbered pages (/page/2/); it forbids the
WordPress API (/wp-json/), filters (?filter_, ?min_price=) and sorting (?orderby=), which
the bot never uses. Each category page lists 12 products with price, "was" price, stock and
barcode; a product page carries standard product data (JSON-LD) for pasted links.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from .. import installments
from .amazon import guess_brand
from .base import Product, Store, looks_like_phone, parse_price

BASE = "https://mobilaty.com"
# Arabic category pages: phones, tablets, laptops, accessories
PHONES = "/ar/product-category/%d8%a7%d9%84%d9%87%d9%88%d8%a7%d8%aa%d9%81/"
CATEGORIES = [
    PHONES,
    "/ar/product-category/%d8%aa%d8%a7%d8%a8%d9%84%d8%aa/",
    "/ar/product-category/%d9%84%d8%a7%d8%a8-%d8%aa%d9%88%d8%a8/",
    "/ar/product-category/%d8%a7%d9%83%d8%b3%d8%b3%d9%88%d8%a7%d8%b1%d8%a7%d8%aa/",
]
_LD = re.compile(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', re.S)
_LAST_PAGE = re.compile(r"/page/(\d+)/")


def mobilaty_sku(text: str) -> str:
    """The shop's SKU box: a barcode ('194644213954') is the product's id. Anything else ('XIAOMI-BAND-11',
    'SKU: Y500') is not: its digits alone ('11', '500') are shared by other products and mixed their prices
    (Band 11 at 2,799 'down 78%'). Those go by the product's link instead."""
    codes = re.findall(r"[A-Za-z0-9][A-Za-z0-9._/-]*", text or "")   # the label ('رمز المنتج', 'SKU:') aside
    code = codes[-1] if codes else ""
    return code if code.isdigit() and len(code) >= 5 else ""


class Mobilaty(Store):
    name = "mobilaty"
    label = "Mobilaty"
    min_delay = 4.0
    max_delay = 8.0

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"
        self._pages: dict[str, int] = {}

    def owns(self, url: str) -> bool:
        return "mobilaty.com" in url

    async def search(self, query: str) -> list[Product]:
        return []

    def priority(self) -> list[tuple[str, int]]:
        return [(PHONES, 2)]           # the newest phones every run; the rest comes in the rotation

    async def plan(self) -> list[tuple[str, int]]:
        """Every numbered page of each category (about 35); a category's page count is read from its first page."""
        out = []
        for cat in CATEGORIES:
            n = self._pages.get(cat)
            if n is None:
                try:
                    html = await self._get(BASE + cat)
                    n = max([int(x) for x in _LAST_PAGE.findall(html)] or [1])
                except Exception:
                    n = 1
                self._pages[cat] = n
            out += [(cat if i == 1 else f"{cat}page/{i}/", 1) for i in range(1, n + 1)]
        return out

    async def crawl(self, target: str, pages: int) -> list[Product]:
        out = []
        for i in range(1, pages + 1):
            url = BASE + (target if i == 1 else f"{target.split('page/')[0]}page/{i}/")
            got = self.parse_listing(await self._get(url), phones=target.startswith(PHONES), sold_out_too=True)
            out += got
            if len(got) < 12:
                break
        return out

    def parse_listing(self, html: str, phones: bool = False, sold_out_too: bool = False) -> list[Product]:
        soup = BeautifulSoup(html, "lxml")
        out = []
        for it in soup.select("div.wd-product"):
            classes = it.get("class") or []
            in_stock = "instock" in classes
            if not in_stock and not sold_out_too:
                continue
            a = it.select_one(".wd-entities-title a") or it.select_one("h3 a")
            price_box = it.select_one(".price")
            if not a or not price_box or not a.get("href"):
                continue
            now = price_box.select_one("ins .amount") or price_box.select_one(".amount")
            was = price_box.select_one("del .amount")
            price = parse_price(now.get_text(strip=True) if now else None)
            if not price:
                continue
            list_price = parse_price(was.get_text(strip=True)) if was else None
            title = a.get_text(" ", strip=True)
            img = it.select_one("img")
            image = None
            if img:
                image = img.get("data-src") or img.get("src")
                if image and image.startswith("data:"):
                    image = None
            gw = it.select_one(".be-loop-gw-info")
            plan = installments.mobilaty_plan(gw.get("aria-label") or gw.get_text(" ") if gw else "")
            sku = mobilaty_sku(it.select_one(".wd-product-sku").get_text(strip=True)
                               if it.select_one(".wd-product-sku") else "")
            out.append(Product(
                store=self.name, sku=sku or a["href"].split("?", 1)[0], title=title, price=price,
                url=a["href"].split("?", 1)[0],
                list_price=list_price if list_price and list_price > price else None,
                image=image, brand=guess_brand(title),
                category="mobiles" if (phones and price >= 1500) or looks_like_phone(title, price) else None,
                in_stock=in_stock, installment=installments.encode(plan),
            ))
        return out

    async def fetch(self, url: str) -> Product | None:
        url = url.split("?", 1)[0]
        return self.parse_product(await self._get(url), url)

    def parse_product(self, html: str, url: str) -> Product | None:
        for m in _LD.finditer(html):
            try:
                data = json.loads(m.group(1))
            except ValueError:
                continue
            nodes = data.get("@graph", [data]) if isinstance(data, dict) else data
            for n in nodes if isinstance(nodes, list) else []:
                if not (isinstance(n, dict) and n.get("@type") == "Product" and n.get("offers")):
                    continue
                offer = n["offers"][0] if isinstance(n["offers"], list) else n["offers"]
                try:
                    price = float(offer.get("price") or 0)
                except (TypeError, ValueError):
                    continue
                if price <= 0:
                    continue
                listed = [float(s.get("price") or 0) for s in offer.get("priceSpecification") or []
                          if isinstance(s, dict) and "ListPrice" in str(s.get("priceType", ""))]
                title = n.get("name") or ""
                image = n.get("image")
                if isinstance(image, list):
                    image = image[0] if image else None
                if isinstance(image, dict):
                    image = image.get("url")
                return Product(
                    store=self.name, sku=mobilaty_sku(str(n.get("sku") or "")) or url, title=title, price=price, url=url,
                    list_price=max(listed) if listed and max(listed) > price else None,
                    image=image if isinstance(image, str) else None, brand=guess_brand(title),
                    category="mobiles" if looks_like_phone(title, price) else None,
                    in_stock="InStock" in str(offer.get("availability", "")),
                )
        return None
