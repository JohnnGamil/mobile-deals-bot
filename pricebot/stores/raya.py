"""Raya Shop (rayashop.com): phones, laptops, TVs and home appliances, from Raya and sellers on its marketplace.

robots.txt keeps category pages open (only account, cart, checkout, /api/ and payments are closed), so the bot
reads the same category pages a visitor opens: /ar/<category>?page=N, 20 products each. The page carries its
data in Nuxt's __NUXT_DATA__ block (a flat list whose items point at each other by index): every product has
its name, final price and stock status.

Two things the bot deliberately ignores:
  * the "regular" price: it is always the final price x 1.25, not a price the product was ever sold at, so a
    "-20%" from it would be a fake discount;
  * the installment plans in that data ("تقسيطي"): they leave out a fee the product page adds (see CHECKED_PLANS).
"""
from __future__ import annotations

import json
import re
import time

from .. import installments
from .amazon import guess_brand
from .base import Product, Store, looks_like_phone

BASE = "https://www.rayashop.com"
PHONES = "smartphones"
SECTIONS = ["smartphones", "tablets", "laptops", "tvs", "refrigerators", "freezers", "washing-machines",
            "dishwashers", "air-conditioners", "cookers", "microwaves", "water-heaters", "vacuum-cleaners",
            "water-dispensers", "fans", "small-appliances", "kitchen-appliances", "headphones-earbuds",
            "smart-watches", "monitors", "printers", "desktops", "gaming", "mobile-accessories"]
MAX_PAGES = 60
_DATA = re.compile(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', re.S)
_WRAPPERS = {"Reactive", "ShallowReactive", "Ref", "ShallowRef", "EmptyRef", "EmptyShallowRef", "NuxtError"}


def nuxt_data(html: str):
    """Rebuild the page's data from Nuxt's flat list (each object's values are indexes into the list)."""
    m = _DATA.search(html or "")
    if not m:
        return None
    try:
        arr = json.loads(m.group(1))
    except ValueError:
        return None
    memo: dict[int, object] = {}

    def at(i):
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(arr):
            return i
        if i in memo:
            return memo[i]
        v = arr[i]
        if isinstance(v, list):
            if v and isinstance(v[0], str) and v[0] in _WRAPPERS:
                memo[i] = None
                out = at(v[1]) if len(v) > 1 else None
            elif v and isinstance(v[0], str) and v[0] in ("Set", "Map", "Date", "RegExp"):
                out = None
            else:
                out = []
                memo[i] = out
                out.extend(at(x) for x in v)
                return out
        elif isinstance(v, dict):
            out = {}
            memo[i] = out
            for k, x in v.items():
                out[k] = at(x)
            return out
        else:
            out = v
        memo[i] = out
        return out

    return at(0)


def _walk(o, hit, seen=None):
    seen = set() if seen is None else seen
    if isinstance(o, dict):
        if id(o) in seen:
            return
        seen.add(id(o))
        if hit(o):
            yield o
            return
        for v in o.values():
            yield from _walk(v, hit, seen)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v, hit, seen)


# Raya's product page ("خطط الدفع"), read on 29/12/2026 on four products from 7,299 to 126,666, the same on all: of 14
# banks only the National Bank gives the cash price split with no interest and no fee, for 6 months. CIB's "12 شهر 0%" is
# on a price 25% above the cash one, and Raya's own plans ("تقسيطي") may carry a fee that the category page doesn't show,
# so neither counts. The bot reads the banks itself every 6 hours (PLAN_STEPS); this is for before that, for 7 days at most.
CHECKED_PLANS = [("البنك الأهلي", 6, 7000)]
CHECKED_AT = 1798495200          # 29/12/2026
CHECKED_FOR = 7 * 86400


LEAST = 7000                     # the cheapest phone whose plans were read
TABLE_FOR = 3 * 86400            # a table nobody could read again for 3 days no longer counts
# Pressed on an ordinary product page, as a visitor does: "استكشف كل خطط الدفع", "تقسيط البنوك", then each bank.
PLAN_STEPS = ["""(async()=>{const w=ms=>new Promise(r=>setTimeout(r,ms));const vis=e=>e.getClientRects().length;
const T=e=>(e.innerText||'').replace(/\\s+/g,' ').trim();
const leaf=t=>[...document.querySelectorAll('*')].filter(e=>vis(e)&&T(e)===t).pop();
let b;for(let i=0;i<20&&!b;i++){await w(1500);const p=document.querySelector('.installment-plans-section');
if(p)p.scrollIntoView({block:'center'});b=leaf('استكشف كل خطط الدفع')}
if(!b)return null;const seller=T(document.body).match(/بيع بواسطة (\\S+)/)?.[1]||'';b.click();await w(3000);
let box=leaf('خطط الدفع');while(box&&box.parentElement&&!/تقسيط البنوك/.test(T(box)))box=box.parentElement;
if(!box)return null;box=box.parentElement||box;const tab=leaf('تقسيط البنوك');if(!tab)return null;tab.click();await w(2500);
const out=[];for(const i of [...box.querySelectorAll('img')].filter(vis)){(i.closest('button,label,[role=button]')||i).click();
await w(700);out.push([i.alt.trim(),T(box).split('متاح أثناء').pop().split('كيف')[0].slice(0,900)])}
return {seller,banks:out}})()"""]
_PLAN = re.compile(r"(\d+) (?:شهر|شهور) (\d+)% فائدة (\d+)% رسوم ([\d,]+(?:\.\d+)?) ج م /شهر")


def shown_plans(read, prices) -> list[tuple[str, int, float]] | None:
    """The banks' plans as the product page shows them for a phone at this (cash) price: no interest, no fees, and the
    monthly amount times the months is that price. None when no table was shown, or the phone isn't Raya's own."""
    if not read or not str(read.get("seller")).lower().startswith("raya"):
        return None
    out, seen, price = [], 0, min(prices)
    for bank, text in read.get("banks") or []:
        if not bank or not re.match(rf"\s*(?:الشراء\s+)?{re.escape(bank)}\b", text):
            continue                               # the table shown is another bank's
        for months, interest, fees, amount in _PLAN.findall(text):
            seen += 1
            if interest == fees == "0" and installments.adds_up(float(amount.replace(",", "")), int(months), price):
                out.append((installments.arabic_name(bank), int(months), LEAST))
    return out if seen else None


def checked_plan(price: float, now: float | None = None, read: tuple | None = None) -> tuple | None:
    if read and 0 <= (now or time.time()) - read[0] < TABLE_FOR:
        return installments.best([(name, months) for name, months, least in read[1] if price >= least])
    if (now or time.time()) - CHECKED_AT >= CHECKED_FOR:
        return None
    return installments.best([(name, months) for name, months, least in CHECKED_PLANS if price >= least])


def sold_by_raya(it: dict) -> bool:
    """The plans were read on what Raya itself sells ("Rayashop Mobile"), not on its marketplace's sellers."""
    seller = it.get("seller")
    return isinstance(seller, dict) and str(seller.get("firstname") or "").lower().startswith("raya")


class Raya(Store):
    name = "raya"
    label = "Raya Shop"
    min_delay = 8.0
    max_delay = 14.0
    min_interval = 3 * 3600

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"
        self.plans_read: tuple | None = None  # (when, table): the scanner puts here what the bot read itself
        self._pages: dict[str, int] = {}     # section -> pages it has, learnt from the page itself

    def owns(self, url: str) -> bool:
        return "rayashop.com" in url

    async def search(self, query: str) -> list[Product]:
        return []

    def priority(self) -> list[tuple[str, int]]:
        return [(PHONES, self._pages.get(PHONES, 17))]

    async def plan(self) -> list[tuple[str, int]]:
        out = []
        for sec in SECTIONS[1:]:
            # a section's size is learnt from its first page: until then, read only that page (no 404 guesses)
            out += [(f"{sec}?page={n}", 1) for n in range(1, min(self._pages.get(sec, 1), MAX_PAGES) + 1)]
        return out

    async def crawl(self, target: str, pages: int) -> list[Product]:
        sec, _, q = target.partition("?page=")
        start = int(q) if q.isdigit() else 1
        out: list[Product] = []
        for n in range(start, start + pages):
            html = await self._get(f"{BASE}/ar/{sec}" + (f"?page={n}" if n > 1 else ""))
            got, total = self.parse_listing(html, phones=sec == PHONES)
            if total:
                self._pages[sec] = min(total, MAX_PAGES)
            out += got
            if not got or (total and n >= total):
                break
        return out

    def parse_listing(self, html: str, phones: bool = False) -> tuple[list[Product], int]:
        root = nuxt_data(html)
        if root is None:
            return [], 0
        total = 0
        for info in _walk(root, lambda o: "total_pages" in o and "current_page" in o):
            try:
                total = max(total, int(info["total_pages"]))
            except (TypeError, ValueError):
                pass
        out = []
        for it in _walk(root, lambda o: "url_key" in o and "price_range" in o and "name" in o):
            try:
                price = float(it["price_range"]["minimum_price"]["final_price"]["value"])
            except (KeyError, TypeError, ValueError):
                continue
            p = self._product(it, price, phones)
            if p:
                out.append(p)
        return out, total

    def _product(self, it: dict, price: float, phones: bool) -> Product | None:
        title = re.sub(r"\s+", " ", str(it.get("name") or "")).strip()
        key = it.get("url_key")
        if not title or not key or price <= 0 or price >= 9_999_999:
            return None
        if re.search(r"مستعمل|مجدد|refurbished|used", title, re.I):
            return None
        cats = [c.get("url_key") or "" for c in it.get("categories") or [] if isinstance(c, dict)]
        thumb = it.get("thumbnail")
        img = thumb.get("url") if isinstance(thumb, dict) else (thumb if isinstance(thumb, str) else None)
        is_phone = (phones or PHONES in cats) and price >= 1500 or looks_like_phone(title, price)
        cat_name = next((c.get("name") for c in it.get("categories") or [] if isinstance(c, dict)
                         and c.get("url_key") in SECTIONS), None)
        return Product(
            store=self.name, sku=str(it.get("sku") or key), title=title, price=price, url=f"{BASE}/ar/{key}",
            list_price=None,                 # Raya's "regular" price is always final x 1.25: not a real discount
            image=img if isinstance(img, str) and img.startswith("http") else None, brand=guess_brand(title),
            category="mobiles" if is_phone else cat_name,
            in_stock=str(it.get("stock_status") or "IN_STOCK").upper() == "IN_STOCK",
            installment=installments.encode(checked_plan(price, read=self.plans_read) if sold_by_raya(it) else None),
        )

    async def fetch(self, url: str) -> Product | None:
        """A pasted product link: https://www.rayashop.com/ar/<url_key> (or /en/...)."""
        m = re.search(r"rayashop\.com/(?:ar|en)/([^/?#]+)", url)
        if not m:
            return None
        html = await self._get(f"{BASE}/ar/{m.group(1)}")
        root = nuxt_data(html)
        if root is None:
            return None
        for it in _walk(root, lambda o: o.get("url_key") == m.group(1) and "name" in o and "price" in o):
            try:
                price = float(it.get("price") or 0)
            except (TypeError, ValueError):
                continue
            return self._product(it, price, False)
        return None
