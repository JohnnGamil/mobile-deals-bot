"""Discount codes from public coupon sites that answer cloud servers.

robots.txt of both sites allows these pages. Every code keeps the site's own
description, which usually states the cap ("10% حتى 50 جنيه"), so the bot can say
honestly how much a code really saves.
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from .base import PARSER, Store

SOURCES = [
    # (store, url, parser)
    ("noon", "https://codezmart.net/store/noon-egypt", "codezmart"),
    ("amazon", "https://code-khasem.com/ar-eg/coupons/amazon-egypt", "codekhasem"),
]
_CODE = re.compile(r"^[A-Z0-9]{3,12}$")
_OFFER = re.compile(r'"name":"([^"]+)","url":"[^"]+","image":"[^"]*","identifier":"([^"]+)"')


class CouponSites(Store):
    name = "couponsites"
    label = "Coupon sites"
    min_delay = 2.0
    max_delay = 4.0

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"

    def owns(self, url: str) -> bool:
        return False

    async def codes(self) -> list[dict]:
        out: list[dict] = []
        for store, url, kind in SOURCES:
            try:
                html = await self._get(url)
            except Exception:
                continue
            out += parse_codezmart(html, store) if kind == "codezmart" else parse_codekhasem(html, store)
        return out


def parse_codezmart(html: str, store: str) -> list[dict]:
    """JSON-LD offers: name holds the cap, identifier the code. Keep the most informative name per code."""
    best: dict[str, str] = {}
    for name, code in _OFFER.findall(html):
        if not _CODE.match(code):
            continue
        name = name.replace("\\u0026", "&")
        score = ("حتى" in name or "حد أقصى" in name, "موبايل" in name)
        if code not in best or score > (("حتى" in best[code] or "حد أقصى" in best[code]), "موبايل" in best[code]):
            best[code] = name
    return [{"store": store, "code": c, "details": f"{n} (codezmart.net)"} for c, n in best.items()]


def parse_codekhasem(html: str, store: str) -> list[dict]:
    soup = BeautifulSoup(html, PARSER)
    out, seen = [], set()
    for ta in soup.select('textarea[name="coupon_code"]'):
        code = ta.get_text(strip=True)
        if not _CODE.match(code) or code in seen:
            continue
        seen.add(code)
        p = ta.find_next("p")
        details = p.get_text(" ", strip=True)[:220] if p else ""
        out.append({"store": store, "code": code, "details": f"{details} (code-khasem.com)"})
    return out
