"""Noon prices, read from the Pricena price-comparison site (eg.pricena.com).

Noon itself refuses automated connections, so the bot does not touch noon.com.
Pricena lists noon's price (and noon coupons such as "10% off coupon from noon")
for every phone on its category pages, and its robots.txt allows crawling those
pages (it only disallows store pages, search filters and internal endpoints).
The bot identifies itself honestly and waits between requests.

If you later get an official noon affiliate feed, replace `crawl` with a reader
for it; nothing else in the bot needs to change.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from .amazon import guess_brand, parse_coupon
from .base import PARSER, Product, Store, looks_like_phone, parse_price

BASE = "https://eg.pricena.com"
_VARIATIONS = re.compile(r"\s*\[\d+\s+variations?\]\s*$", re.I)


def listing_category(target: str) -> str:
    """'/en/groceries/drinks' -> 'groceries drinks': department and section, for sorting into our sections."""
    parts = [p for p in target.split("|")[0].strip("/").split("/")[1:3]]
    return " ".join(parts).replace("-", " ")


class Noon(Store):
    name = "noon"
    label = "Noon"
    min_delay = 3.0
    max_delay = 6.0

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"

    def owns(self, url: str) -> bool:
        return "noon.com" in url or "pricena.com" in url

    async def plan(self) -> list[tuple[str, int]]:
        """Every Pricena category (supermarket, home, kids, books...), page 1 each."""
        from pathlib import Path
        f = Path(__file__).resolve().parent.parent / "data" / "pricena_categories.txt"
        paths = [ln.strip() for ln in f.read_text(encoding="utf-8").splitlines()
                 if ln.strip().startswith("/en/") and "/store/" not in ln]
        return [(p, 1) for p in paths]

    async def search(self, query: str) -> list[Product]:
        return []

    async def crawl(self, target: str, pages: int) -> list[Product]:
        """target: a Pricena category path, e.g. '/en/mobile-tablets/mobile-phones'."""
        out: list[Product] = []
        if "|" in target:   # one page of a section: "/en/computers/laptops|3"
            path, page = target.split("|", 1)
            return self.parse_listing(await self._get(BASE + path + (f"/page/{page}" if page != "1" else "")), path)
        for page in range(1, pages + 1):
            url = BASE + target + (f"/page/{page}" if page > 1 else "")
            items = self.parse_listing(await self._get(url), target)
            out += items
            if not items:
                break
        return out

    @staticmethod
    def _images(soup: BeautifulSoup) -> dict[str, str]:
        """product url -> image, from the page's JSON-LD."""
        imgs: dict[str, str] = {}
        for tag in soup.select('script[type="application/ld+json"]'):
            try:
                data = json.loads(tag.string or "")
            except ValueError:
                continue
            for node in data if isinstance(data, list) else [data]:
                for el in node.get("itemListElement", []) if isinstance(node, dict) else []:
                    item = el.get("item", el) if isinstance(el, dict) else {}
                    if isinstance(item, dict) and item.get("url") and item.get("image"):
                        imgs[item["url"]] = item["image"]
                if isinstance(node, dict) and node.get("@type") == "Product" and node.get("url"):
                    imgs[node["url"]] = node.get("image", "")
        return imgs

    def parse_listing(self, html: str, target: str = "/en/mobile-tablets/mobile-phones") -> list[Product]:
        soup = BeautifulSoup(html, PARSER)
        images = self._images(soup)
        out: list[Product] = []
        for it in soup.select(".item.desktop"):
            link = it.select_one(".name h2 a")
            if not link:
                continue
            noon_btn = next((b for b in it.select("button[data-storename]")
                             if b.get("data-storename", "").strip().lower() == "noon"), None)
            if noon_btn is None:
                continue          # noon does not sell this phone
            price = parse_price(noon_btn.get("data-price"))
            if not price:
                continue
            title = _VARIATIONS.sub("", link.get_text(" ", strip=True))
            url = link.get("href", "")
            offer = it.select_one(".caption .offer")
            coupon, coupon_price = None, None
            if offer and "noon" in offer.get_text().lower():
                coupon, _ = parse_coupon(offer.get_text(" ", strip=True), price)
                pct = re.search(r"(\d+)\s*%", offer.get_text())
                if coupon and pct:
                    coupon = f"كوبون من نون: خصم {pct.group(1)}%"
                # noon coupons have a maximum discount that Pricena doesn't show (OM30 took only
                # EGP 25 off a 9,199 phone), so we never claim a price after the coupon here
                coupon_price = None
            peers = []
            for b in it.select("button[data-storename]"):
                name = b.get("data-storename", "").strip()
                pr = parse_price(b.get("data-price"))
                if name.lower() != "noon" and pr:
                    peers.append((name, pr))
            out.append(Product(
                peers=peers or None,
                store=self.name,
                sku=noon_btn.get("data-product") or it.get("id", url),
                title=title,
                price=price,
                url=url,
                image=images.get(url),
                brand=guess_brand(title) or (title.split()[0].lower() if title else None),
                category=("mobiles" if "mobile-phones" in target and looks_like_phone(title, price)
                          else listing_category(target)),
                coupon=coupon, coupon_price=coupon_price,
            ))
        return out

    async def fetch(self, url: str) -> Product | None:
        return None   # tracking single noon links is not supported; noon phones are crawled automatically


CODE_STORES = {"amazon eg": "amazon", "amazon": "amazon", "noon": "noon", "jumia": "jumia"}


def parse_codes(html: str) -> list[dict]:
    """Pricena's discount codes page -> [{store, code, details}] for Amazon / Noon / Jumia."""
    soup = BeautifulSoup(html, PARSER)
    out, seen = [], set()
    for box in soup.select('div.white-page[id^="offer-description-"]'):
        img = box.select_one("img[alt]")
        code_el = box.select_one("h3 span")
        details = box.select_one("div.bmargin")
        store = CODE_STORES.get((img.get("alt", "") if img else "").strip().lower())
        code = code_el.get_text(strip=True) if code_el else ""
        if not (store and code) or (store, code) in seen:
            continue
        seen.add((store, code))
        out.append({"store": store, "code": code,
                    "details": details.get_text(" ", strip=True) if details else ""})
    return out


async def fetch_codes(store: Noon) -> list[dict]:
    return parse_codes(await store._get(BASE + "/en/offers/discountcodes"))
