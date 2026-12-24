"""Kimo Store (kimostore.net): phones, laptops, computer parts, networking and accessories.

A Shopify store like Dream 2000: the public catalog feed /products.json lists every product and version
(colours) with its price, its "was" price and whether it can be bought; robots.txt leaves it open.
Used and refurbished items (its "USED LAPTOP", "USED MONITOR"... types) are left out: they aren't
comparable with new ones.
"""
from __future__ import annotations

from ..verify import is_used
from .dream2000 import Dream2000

KINDS = {"MOBILE PHONE": "موبايل", "TABLETS": "تابلت", "LAPTOP": "لابتوب", "LAPTOPS": "لابتوب",
         "KEYBOARD": "كيبورد", "MOUSE": "ماوس", "LAPTOP BAG": "شنطة لابتوب", "CHARGERS": "شاحن موبايل",
         "CHARGER CABLES": "كابل شحن", "SPEAKER": "سماعات", "PORTABLE SPEAKER": "سماعات", "EARBUDS": "سماعات",
         "HEADPHONES": "سماعات", "SMART WATCH": "ساعة ذكية", "MONITOR": "شاشة كمبيوتر", "COMPUTER CASE": "كمبيوتر",
         "SURVEILLANCE CAMERAS": "كاميرا مراقبة", "POWER BANK": "باور بانك", "HEADSET": "سماعات",
         "GAMEPAD": "controller", "RACING WHEEL": "controller", "WEBCAM": "computer accessories",
         "PC POWER SUPPLY": "computer accessories", "PROCESSOR": "computer accessories", "RAM": "computer accessories",
         "SWITCH": "networking", "NVR": "كاميرا مراقبة", "PRESENTER": "computer accessories",
         "BARCODE READER": "باركود", "USB FLASH DRIVE": "فلاشة", "CONVERTERS & CONNECTORS": "computer accessories",
         "CONNECTING SOLUTIONS": "computer accessories", "INK": "طابعة", "CARTRIDGE": "طابعة",
         "MOBILE RACK": "حامل موبايل", "EASY CAPTURE": "computer accessories", "TELEPHONES": "home"}


class Kimo(Dream2000):
    name = "kimo"
    label = "Kimo Store"
    base_url = "https://www.kimostore.net"
    pages = 20                          # over 3,000 products (Dec 2026); pages past the end come back empty
    priority_collections: list[str] = []
    min_interval = 3 * 3600
    # its feed answered "too many requests" (429) on the first run: a page of 250 products every 20-30 s,
    # and a short share of the crawl, so a full pass spreads over several runs
    min_delay = 20.0
    max_delay = 30.0
    budget_factor = 0.4

    def skip(self, item: dict) -> bool:
        kind = (item.get("product_type") or "").upper()
        t = (item.get("title") or "").lower()
        return "USED" in kind or "REFURBISHED" in kind or "used" in t.split() or is_used(t, "mobiles")

    def is_phone_type(self, kind: str) -> bool:
        return kind.strip().upper() == "MOBILE PHONE"

    def kind_name(self, kind: str) -> str:
        return KINDS.get(kind.strip().upper(), kind.title())
