"""XPRS (myxprs.com): an Egyptian phone shop (Samsung, Honor, Xiaomi, Vivo, Oppo, Infinix, Realme) that sells
at 0% interest, no fees and no down payment, the same as cash.

A Shopify store like Dream 2000: the public catalog feed /products.json lists every product and version with its
price, its "was" price and whether it can be bought; robots.txt leaves it open (only sorted or combined collection
URLs, cart, checkout and account are closed, and those are never used).
"""
from __future__ import annotations

from ..verify import is_used
from .dream2000 import Dream2000


class Xprs(Dream2000):
    name = "xprs"
    label = "XPRS"
    base_url = "https://myxprs.com"
    pages = 4                           # a few hundred products (Dec 2026); pages past the end come back empty
    priority_collections = ["mobile-phones-egypt"]
    min_interval = 3 * 3600
    # like the other Shopify feeds: a page every 20-30 s and a small share of the crawl, never a burst
    min_delay = 20.0
    max_delay = 30.0
    budget_factor = 0.4

    def skip(self, item: dict) -> bool:
        t = (item.get("title") or "").lower()
        return "used" in t.split() or is_used(t, "mobiles")

    def is_phone_type(self, kind: str) -> bool:
        return kind.strip().lower() in ("mobile phones", "mobile", "mobiles", "smartphones")
