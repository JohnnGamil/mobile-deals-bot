"""Noon and Amazon.eg phone prices through phones7.com (works from cloud servers).

phones7 is a phone price-comparison site. Its robots.txt allows the pages used here
(/en/eg/prices/..., model pages) and disallows ?phnid= links, so the bot never opens
those: it only hands them to the user as the "open in store" link (they redirect to
the store's product page). Each model page lists every version (RAM / storage /
colour) with each store's price, the previous price and the store's coupon code.
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from .amazon import guess_brand
from .base import PARSER, Product, Store, parse_price

BASE = "https://phones7.com"
STORES = {"noon": "noon", "amazon": "amazon"}      # phones7 icon name -> our store
MODEL_RE = re.compile(r"^https://phones7\.com/en/eg/prices/[a-z0-9-]+-price-in-egypt/$")


class Phones7(Store):
    name = "phones7"
    label = "phones7 (Noon + Amazon)"
    min_delay = 2.0
    max_delay = 3.5
    min_interval = 50 * 60     # the whole list at most about once an hour: it's a small site

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"

    def owns(self, url: str) -> bool:
        return "phones7.com" in url

    async def crawl(self, target: str, pages: int) -> list[Product]:
        """target: a listing such as /en/eg/prices/ or /en/eg/brands/samsung-en/."""
        models: list[str] = []
        for n in range(1, pages + 1):
            url = BASE + target + ("" if n == 1 else f"page/{n}/")
            html = await self._get(url)
            for u in self.parse_models(html):
                if u not in models:
                    models.append(u)
        out: list[Product] = []
        for u in models:
            out += self.parse_model(await self._get(u), u)
        return out

    @staticmethod
    def parse_models(html: str) -> list[str]:
        soup = BeautifulSoup(html, PARSER)
        seen = []
        for a in soup.select("a[href]"):
            h = a["href"]
            if MODEL_RE.match(h) and h not in seen:
                seen.append(h)
        return seen

    @staticmethod
    def parse_model(html: str, page_url: str) -> list[Product]:
        soup = BeautifulSoup(html, PARSER)
        h1 = soup.select_one("h1")
        model = re.sub(r"\s+price in egypt.*$", "", h1.get_text(" ", strip=True) if h1 else "", flags=re.I).strip()
        if not model:
            return []
        out: list[Product] = []
        for sec in soup.select("section.vrsphcon"):
            specs = {}
            for info in sec.select(".vrsinfo"):
                hd = info.select_one(".vrsinfohd")
                key = hd.get_text(" ", strip=True) if hd else ""
                specs[key] = info.get_text(" ", strip=True).replace(key, "", 1).strip()
            ram, mem, color = specs.get("Ram", ""), specs.get("Internal Memory", ""), specs.get("Color", "")
            title = " ".join(x for x in [model.title(), f"{ram} RAM" if ram else "", mem, color] if x)
            img = sec.select_one(".meta-image img")
            offers = []
            for box in sec.select(".vrsstrcont"):
                icon = box.select_one("i.phstoico")
                shop = next((c.replace("phstoico-", "") for c in (icon.get("class", []) if icon else [])
                             if c.startswith("phstoico-")), "")
                prc = box.select_one(".vrsstrprc")
                price = parse_price(prc.get_text(" ", strip=True)) if prc else None
                if not price:
                    continue
                old_el = box.select_one(".stoldprice")
                old = parse_price(old_el.get_text()) if old_el else None
                link = box.select_one("a.vrsstrlk")
                code = box.select_one(".stcouponcpy[data-stcopncode]")
                offers.append((shop, price, old, link["href"] if link else page_url,
                               code["data-stcopncode"] if code else None))
            for shop, price, old, url, code in offers:
                store = STORES.get(shop)
                if not store:
                    continue
                vid = re.search(r"phnid=(\d+)&(?:amp;)?vrs=(\d+)", url)
                sku = f"p7-{vid.group(1)}-{vid.group(2)}" if vid else f"p7-{abs(hash(title)) % 10**9}"
                out.append(Product(
                    store=store, sku=sku, title=title, price=price, url=url,
                    # previous price on phones7 only counts as a discount when it really went down
                    list_price=old if old and old > price else None,
                    image=img.get("src") if img else None,
                    brand=guess_brand(model), category="mobiles",
                    coupon=f"كود {'نون' if store == 'noon' else 'أمازون'} من phones7 — الكود: {code}" if code else None,
                    peers=[(s, p) for s, p, *_ in offers if s != shop],
                ))
        return out

    async def fetch(self, url: str) -> Product | None:
        return None
