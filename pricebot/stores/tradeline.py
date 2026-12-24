"""Tradeline (tradelinestores.com): Apple's authorised reseller in Egypt: iPhone, Mac, iPad, Watch, AirPods
and accessories at official prices.

A Shopify store like Dream 2000: the public catalog feed /products.json lists every product with its price
and whether it can be bought now; robots.txt leaves it open (only sorted or combined collection URLs,
cart and checkout are closed, and those are never used).
"""
from __future__ import annotations

from ..verify import is_used
from .dream2000 import Dream2000

# Tradeline's own product types, named the way the section rules understand
KINDS = {"Accessories": "إكسسوارات موبايل", "iPhone Case": "جراب موبايل", "Cables & Cords": "كابل شحن", "Charging Essentials": "شاحن موبايل",
         "Apple Watch Bands": "ساعة ذكية", "Apple Watch": "ساعة ذكية", "AirPods Case": "إكسسوارات موبايل",
         "Headphones & Earphones": "سماعات", "Speaker": "سماعات", "MacBook Pro": "لابتوب", "MacBook Air": "لابتوب",
         "iMac": "كمبيوتر", "Mac mini": "كمبيوتر", "iPad": "تابلت", "iPad Air": "تابلت", "iPad Pro": "تابلت",
         "iPad mini": "تابلت", "iPad Case": "إكسسوارات تابلت", "Mac Accessories": "إكسسوارات كمبيوتر"}


class Tradeline(Dream2000):
    name = "tradeline"
    label = "Tradeline"
    base_url = "https://tradelinestores.com"
    pages = 10                          # about 2,000 products (Dec 2026); pages past the end come back empty
    priority_collections: list[str] = []
    min_interval = 3 * 3600
    # its feed answered "too many requests" (429) on the first run: a page of 250 products every 20-30 s,
    # and a short share of the crawl, so a full pass spreads over several runs
    min_delay = 20.0
    max_delay = 30.0
    budget_factor = 0.4

    def skip(self, item: dict) -> bool:
        t = (item.get("title") or "").lower()
        return is_used(t, "mobiles") or "gift card" in t

    def is_phone_type(self, kind: str) -> bool:
        return kind.strip().lower() == "iphone"

    def kind_name(self, kind: str) -> str:
        return KINDS.get(kind.strip(), kind)
