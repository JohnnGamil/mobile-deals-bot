"""Vodafone Egypt e-shop (eshop.vodafone.com.eg): phones, accessories, TVs, laptops, gaming.

robots.txt allows product pages (/ar/prod/...) and lists them all in its sitemap.
Category pages are drawn in the browser, so the bot reads the product pages, which
carry the price in standard product data (JSON-LD) and meta tags. Pages that pick
a colour or storage (?Color=, ?Storage=) are disallowed and never fetched.
"""
from __future__ import annotations

import json
import re

from .. import installments
from .amazon import guess_brand
from .base import Product, Store, looks_like_phone

BASE = "https://eshop.vodafone.com.eg"
SITEMAP = BASE + "/sitemap-ar.xml"
_LD = re.compile(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', re.S)
_META = re.compile(r'<meta[^>]+property="product:(price|sale_price):amount"[^>]+content="([\d.]+)"')


_PHONE_PAGE = re.compile(r"/ar/prod/(?:samsung-galaxy|apple-iphone|iphone|xiaomi|redmi|poco|honor|oppo|realme|"
                         r"infinix|vivo|nokia|tecno|motorola|huawei|oneplus|google-pixel)")
_NOT_PHONE = re.compile(r"case|cover|watch|buds|tab|charger|band|screen|glass|folio|tv|monitor|speaker|cable")


def is_phone_page(path: str) -> bool:
    return bool(_PHONE_PAGE.search(path)) and not _NOT_PHONE.search(path.rsplit("/", 1)[-1])


class Vodafone(Store):
    name = "vodafone"
    label = "Vodafone"
    PHONES_PER_RUN = 35
    min_delay = 3.0
    max_delay = 6.0

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"
        self._pages: list[str] | None = None
        self._phone_cursor = 0

    def owns(self, url: str) -> bool:
        return "vodafone.com.eg" in url

    async def search(self, query: str) -> list[Product]:
        return []

    async def plan(self) -> list[tuple[str, int]]:
        """Every product page in the Arabic sitemap (about 800)."""
        if self._pages is None:
            xml = await self._get(SITEMAP)
            urls = re.findall(r"<loc>(https://eshop\.vodafone\.com\.eg/ar/prod/[^<?]+)</loc>", xml)
            self._pages = sorted(set(u.replace(BASE, "") for u in urls))
        return [(p, 1) for p in self._pages if not is_phone_page(p)]

    def priority(self) -> list[tuple[str, int]]:
        """Phones come first: a share of the phone pages every run, so all of them are read about every 3 runs
        (in the long rotation of 700 pages a phone could wait hours)."""
        phones = [p for p in self._pages or [] if is_phone_page(p)]
        if not phones:
            return []
        if self._phone_cursor == 0 and not getattr(self, "_read_all", False):
            self._read_all = True              # the first run after a start reads every phone once
            return [(p, 1) for p in phones]
        start = self._phone_cursor % len(phones)
        share = phones[start:start + self.PHONES_PER_RUN] + phones[:max(0, start + self.PHONES_PER_RUN - len(phones))]
        self._phone_cursor = start + len(share)
        return [(p, 1) for p in share]

    async def crawl(self, target: str, pages: int) -> list[Product]:
        url = BASE + target.split("|")[0]
        return self.parse_products(await self._get(url), url)

    async def fetch(self, url: str) -> Product | None:
        if "?" in url:
            url = url.split("?", 1)[0]   # colour/storage pages are disallowed: read the main page
        found = self.parse_products(await self._get(url), url)
        return min(found, key=lambda p: p.price) if found else None

    def parse_product(self, html: str, url: str) -> Product | None:
        found = self.parse_products(html, url)
        return min(found, key=lambda p: p.price) if found else None

    def parse_products(self, html: str, url: str) -> list[Product]:
        """Every version on the page that is in stock.

        The page's product data lists each version (storage + colour) with its own price
        (hasVariant), so the versions are read here without opening their own pages.
        The page title in that data is written for search engines ("ايفون 17 في مصر |
        السعر والمواصفات"); a version's own name ("iPhone 17 256GB White") is the real one."""
        main = None
        for m in _LD.finditer(html):
            try:
                data = json.loads(m.group(1))
            except ValueError:
                continue
            nodes = data.get("@graph", [data]) if isinstance(data, dict) else data
            for n in nodes if isinstance(nodes, list) else []:
                if isinstance(n, dict) and n.get("@type") in ("ProductGroup", "Product") and n.get("offers"):
                    main = n
                    break
            if main:
                break
        if not main:
            return []
        meta = dict(_META.findall(html))
        was = float(meta.get("price", 0) or 0)
        brand_name = (main.get("brand") or {}).get("name") if isinstance(main.get("brand"), dict) else None
        image = main.get("image") if isinstance(main.get("image"), str) else None
        page_url = (main.get("url") or url).split("?", 1)[0]

        # the shop's own data: each version's monthly amount ("installmentPerMonth"), next to its sku
        monthly: dict[str, float] = {}
        marks = list(re.finditer(r'"sku":"(\w+)"', html))
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(html)
            per = re.search(r'"installmentPerMonth":([\d.]+)', html[m.end():end])
            if per and float(per.group(1)) > 0:
                monthly.setdefault(m.group(1), float(per.group(1)))

        def make(node: dict, title: str, sku: str, list_price: float | None) -> Product | None:
            offer = node.get("offers") if isinstance(node.get("offers"), dict) else (node.get("offers") or [{}])[0]
            if not isinstance(offer, dict) or "InStock" not in str(offer.get("availability", "InStock")):
                return None
            try:
                price = float(offer.get("price") or 0)
            except (TypeError, ValueError):
                return None
            if price <= 0:
                return None
            title = clean_title(title)
            n = installments.months_for(monthly[sku], price) if sku in monthly else None
            return Product(
                installment=installments.encode(("فودافون", n)) if n else None,
                store=self.name, sku=sku, title=title, price=price, url=page_url,
                list_price=list_price if list_price and list_price > price else None,
                image=node.get("image") if isinstance(node.get("image"), str) else image,
                brand=guess_brand(title) or (brand_name.lower() if brand_name else None),
                category="mobiles" if looks_like_phone(title, price) else None,
            )

        out = []
        for v in main.get("hasVariant") or []:
            if isinstance(v, dict) and v.get("name"):
                p = make(v, v["name"], str(v.get("sku") or v.get("@id") or v["name"]), None)
                if p:
                    out.append(p)
        if out:
            return out
        sku = str(main.get("sku") or main.get("@id") or url.rsplit("/", 1)[-1]).lstrip("#")
        p = make(main, main.get("name") or "", sku, was)
        return [p] if p else []


_SEO_TAIL = re.compile(r"\s*(?:\||:|-)\s*(?:السعر|سعر|المواصفات|price|specs).*$|\s+في مصر\b.*$", re.I)


def clean_title(title: str) -> str:
    """'ايفون 17 في مصر | السعر والمواصفات والألوان' -> 'ايفون 17'."""
    t = (title or "").strip()
    t2 = _SEO_TAIL.sub("", t).strip()
    return t2 or t
