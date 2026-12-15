"""Jumia Egypt adapter.

Jumia's robots.txt allows scraping when the bot identifies itself honestly in
its User-Agent (name + a way to contact the owner) and stays under 200
requests per minute; bots with fake browser User-Agents get blocked. So this
adapter sends an honest User-Agent and stays far below that rate. It also
keeps to robots.txt: no /en/, no sort=, no q= (search), no /catalog/.
"""
from __future__ import annotations

from bs4 import BeautifulSoup

from .base import PARSER, Product, Store, parse_price

BASE = "https://www.jumia.com.eg"
MOBILE_CATEGORIES = {"Mobile Phones"}


class Jumia(Store):
    name = "jumia"
    label = "Jumia"
    min_delay = 2.0      # ~20 requests/min, Jumia allows up to 200
    max_delay = 4.0

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"

    def owns(self, url: str) -> bool:
        return "jumia.com.eg" in url

    async def search(self, query: str) -> list[Product]:
        return []  # search (q=) is disallowed in Jumia's robots.txt: we crawl categories instead

    async def crawl(self, target: str, pages: int) -> list[Product]:
        """target: a listing path such as '/ar/mobile-phones/' or '/ar/mobile-phones/samsung/'."""
        out: list[Product] = []
        if "|" in target:   # one page of a section: "/ar/electronics/|7"
            path, page = target.split("|", 1)
            return self.parse_listing(await self._get(BASE + path + (f"?page={page}" if page != "1" else "")))
        for page in range(1, pages + 1):
            url = BASE + target + (f"?page={page}" if page > 1 else "")
            items = self.parse_listing(await self._get(url))
            out += items
            if len(items) < 20:   # last page
                break
        return out

    def parse_listing(self, html: str) -> list[Product]:
        soup = BeautifulSoup(html, PARSER)
        out: list[Product] = []
        for art in soup.select("article.prd"):
            a = art.select_one("a.core")
            name = art.select_one(".name")
            prc = art.select_one(".prc")
            if not (a and name and prc):
                continue
            price = parse_price(prc.get_text())
            sku = a.get("data-ga4-item_id") or a.get("data-gtm-id")
            if not (price and sku):
                continue
            old = art.select_one(".old")
            img = art.select_one("img.img")
            cat2 = a.get("data-ga4-item_category2") or ""
            out.append(Product(
                store=self.name, sku=sku,
                title=name.get_text(" ", strip=True),
                price=price,
                list_price=parse_price(old.get_text()) if old else None,
                url=BASE + a.get("href", ""),
                image=(img.get("data-src") or img.get("src")) if img else None,
                brand=(a.get("data-ga4-item_brand") or None),
                category="mobiles" if cat2 in MOBILE_CATEGORIES else (cat2 or None),
            ))
        return out

    async def fetch(self, url: str) -> Product | None:
        html = await self._get(url)
        soup = BeautifulSoup(html, PARSER)
        title = soup.select_one("h1")
        prc = soup.select_one("span.-b.-ltr.-tal.-fs24, .-fs24.-b")
        price = parse_price(prc.get_text()) if prc else None
        if not (title and price):
            return None
        sku_el = soup.select_one("[data-sku]")
        sku = sku_el.get("data-sku") if sku_el else url.rstrip("/").split("-")[-1].split(".")[0]
        old = soup.select_one(".-tal.-gy5.-lthr, span.-lthr")
        img = soup.select_one("img.-fw, #imgs img")
        return Product(
            store=self.name, sku=sku, title=title.get_text(" ", strip=True), price=price,
            list_price=parse_price(old.get_text()) if old else None, url=url.split("?")[0],
            image=(img.get("data-src") or img.get("src")) if img else None,
        )
