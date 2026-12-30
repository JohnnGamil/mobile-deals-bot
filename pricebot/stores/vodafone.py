"""Vodafone Egypt e-shop (eshop.vodafone.com.eg): phones, accessories, TVs, laptops, gaming.

robots.txt allows product pages (/ar/prod/...) and lists them all in its sitemap.
Category pages are drawn in the browser, so the bot reads the product pages, which
carry the price in standard product data (JSON-LD) and meta tags. Pages that pick
a colour or storage (?Color=, ?Storage=) are disallowed and never fetched.
"""
from __future__ import annotations

import json
import re
import time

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


# The installment table the product page opens ("خطط التقسيط"), read from Vodafone on 29/12/2026 (the same on a
# 7,999 and a 50,999 phone; minimum price per plan). The bot reads the table itself every 6 hours (PLAN_STEPS); this one
# is only for before that, and for 7 days at most. With neither, the product page's own monthly amount (12 months) stays.
CHECKED_PLANS = [("بنك مصر", 6, 500), ("بنك مصر", 9, 1000), ("بنك مصر", 12, 1000), ("بنك مصر", 18, 1500),
                 ("CIB", 6, 500), ("CIB", 12, 500), ("CIB", 18, 500),
                 ("الإمارات دبي الوطني", 6, 1000), ("الإمارات دبي الوطني", 12, 1000),
                 ("كونتكت", 6, 5000), ("كونتكت", 9, 5000), ("كونتكت", 12, 5000)]
CHECKED_AT = 1798495200          # 29/12/2026
CHECKED_FOR = 7 * 86400
SAMPLE_PRICE = 50000
_PROVIDER = {"misr": "بنك مصر", "banq-misr": "بنك مصر", "cib": "CIB", "nbd": "الإمارات دبي الوطني",
             "nbe": "البنك الأهلي", "qnb": "QNB", "adcb": "أبوظبي التجاري", "valu": "فاليو", "contact": "كونتكت",
             "forsa": "فرصة", "souhoola": "سهولة", "halan": "حالًا", "aman": "أمان", "mylo": "مايلو", "sympl": "سيمبل",
             "premium": "بريميم", "seven": "Seven", "klivvr": "كليفر", "tru": "ترو"}


TABLE_FOR = 3 * 86400            # a table nobody could read again for 3 days no longer counts
# Pressed on an ordinary product page, as a visitor does: "خطط التقسيط الشهرى", then each bank and each company.
PLAN_STEPS = ["""(async()=>{const w=ms=>new Promise(r=>setTimeout(r,ms));
for(let i=0;i<60&&!document.querySelector('.payment-methods-header');i++)await w(500);
const h=document.querySelector('.payment-methods-header');if(!h)return null;await w(3000);h.click();
const cash=(document.querySelector('.price-installment-container')?.innerText||'').match(/الإجمالي\\s*([\\d,.]+)\\s*جنيه/)?.[1]||'';
for(let i=0;i<30&&!document.querySelector('.payments-info .plans .plan');i++)await w(500);
const box=document.querySelector('.payments-info');if(!box)return null;const out=[];
for(const kind of ['banks','bnpl']){const t=box.querySelector('.installment-type.'+kind);if(!t)continue;t.click();await w(1500);
const n=box.querySelectorAll('.installments .installment').length;
for(let i=0;i<n;i++){box.querySelectorAll('.installments .installment')[i].click();await w(900);
const on=box.querySelector('.installments .installment.active');if(!on||on!==box.querySelectorAll('.installments .installment')[i])continue;
out.push({kind,logo:on.querySelector('img')?.src||'',name:on.innerText.trim(),plans:[...box.querySelectorAll('.plans .plan')].map(p=>
['.months','.interest','.amount'].map(c=>(p.querySelector(c)?.innerText||'').replace(/\\s+/g,' ').trim()))})}}
return {cash,groups:out}})()"""]


def shown_plans(read, prices) -> list[tuple[str, int, float]] | None:
    """The table as the page shows it: the plans with 0% interest and 0% fees whose monthly amount times its months is
    the cash price on the same page (it opens on one version of the phone, not always the cheapest; `prices` are its
    versions'). None when no table was shown, or it is for another price: no verdict. The page doesn't tell a plan's
    smallest price: the one known from before, or 5,000."""
    groups = (read or {}).get("groups")
    price = float(re.sub(r"[^\d.]", "", (read or {}).get("cash") or "") or 0)
    if not groups or not any(g.get("plans") for g in groups) or price not in {float(p) for p in prices}:
        return None
    least = {(name, months): m for name, months, m in CHECKED_PLANS}
    out = []
    for g in groups:
        name = provider_name({"bankName": g.get("name"), "logo": g.get("logo")})
        if name not in _PROVIDER.values():
            continue                               # a logo we can't put a name to
        for months, terms, amount in g.get("plans") or []:
            n, a = re.match(r"\d+", months), re.search(r"[\d,]+(?:\.\d+)?", amount)
            rates = [float(x) for x in re.findall(r"([\d.]+)\s*%", terms)]
            if n and a and len(rates) == 2 and not any(rates) and "فائدة" in terms and "مصاريف" in terms:
                if not installments.adds_up(float(a.group().replace(",", "")), int(n.group()), price):
                    return None                    # drawn for another version's price
                out.append((name, int(n.group()), least.get((name, int(n.group())), 5000)))
    return out


def provider_name(entry: dict) -> str:
    """Banque Misr comes with no name: its logo (MISR-2.png) and link (installments-info/banq-misr) say it."""
    raw = (entry.get("bankName") or entry.get("name") or entry.get("partnerName") or "").strip()
    keys = [raw.lower().replace(" bank", "").strip(), (entry.get("redirectionUrl") or "").rsplit("/", 1)[-1].lower()]
    logo = (entry.get("logo") or "").split("?", 1)[0].rsplit("/", 1)[-1].lower()
    keys.append(re.sub(r"\d*(?:[-_.\s]|%20).*$", "", logo))         # MISR-2.png, NBD2-2.png, contact%20now-1.png
    for k in keys:
        if k in _PROVIDER:
            return _PROVIDER[k]
    return raw or "بنك"


def zero_plans(data: dict, sample_price: float = SAMPLE_PRICE) -> list[tuple[str, int, float]]:
    """(provider, months, minimum price) for each plan with 0% interest and 0% fees whose monthly amount
    times its months is the price asked about."""
    out = []
    for group in ("bankInstallments", "installmentPartners"):
        for entry in (data or {}).get(group) or []:
            name = provider_name(entry)
            for p in entry.get("plans") or []:
                try:
                    months, amount = int(p.get("months")), float(p.get("installmentAmount") or 0)
                except (TypeError, ValueError):
                    continue
                if (installments._pct_is_zero(p.get("interest")) and installments._pct_is_zero(p.get("fees"))
                        and amount and installments.adds_up(amount, months, sample_price)):
                    out.append((name, months, float(p.get("minTransactions") or 0)))
    return out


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
        self.plans_read: tuple | None = None       # (when, table): the scanner puts here what the bot read itself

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
        if not getattr(self, "_read_all", False):
            self._read_all = True              # the first run after a start reads every phone once
            return [(p, 1) for p in phones]
        start = self._phone_cursor % len(phones)
        share = phones[start:start + self.PHONES_PER_RUN] + phones[:max(0, start + self.PHONES_PER_RUN - len(phones))]
        self._phone_cursor = start + len(share)
        return [(p, 1) for p in share]

    def apply_plans(self, products: list[Product], table=None, now: float | None = None) -> list[Product]:
        """Each product gets the checked plans its price qualifies for, while the check is recent; otherwise the
        product page's own monthly amount stays."""
        if table is None and self.plans_read and 0 <= (now or time.time()) - self.plans_read[0] < TABLE_FOR:
            table = self.plans_read[1]
        if table is None:
            table = CHECKED_PLANS if (now or time.time()) - CHECKED_AT < CHECKED_FOR else []
        for p in products:
            fits = [(name, months) for name, months, least in table if p.price >= least]
            if fits:
                p.installment = installments.encode(installments.best(fits))
        return products

    async def crawl(self, target: str, pages: int) -> list[Product]:
        url = BASE + target.split("|")[0]
        return self.apply_plans(self.parse_products(await self._get(url), url, sold_out_too=True))

    async def fetch(self, url: str) -> Product | None:
        found = await self.fetch_versions(url)
        return min(found, key=lambda p: (not p.in_stock, p.price)) if found else None

    async def fetch_versions(self, url: str) -> list[Product]:
        """Every version on the page, the sold-out ones marked so."""
        if "?" in url:
            url = url.split("?", 1)[0]   # colour/storage pages are disallowed: read the main page
        return self.apply_plans(self.parse_products(await self._get(url), url, sold_out_too=True))

    def parse_product(self, html: str, url: str) -> Product | None:
        found = self.parse_products(html, url)
        return min(found, key=lambda p: p.price) if found else None

    def parse_products(self, html: str, url: str, sold_out_too: bool = False) -> list[Product]:
        """Every version on the page that is in stock (sold_out_too: the others as well, marked so, for the scanner to
        take their old price off).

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

        # the shop dropped that field in December: the payment it prints ("1,333 جنيه شهريًا لمدة 12 شهرًا") says the
        # length, and it is without interest when it divides the price of a version on the page
        text = re.sub(r"<!--.*?-->", "", html, flags=re.S)
        shown = [(float(a.replace(",", "")), int(n)) for a, n in
                 re.findall(r"([\d,]+(?:\.\d+)?)\s*جنيه\s*شهري\S*\s*لمدة\s*(\d+)\s*شهر", text)]
        prices = [float(x) for x in re.findall(r'"price"\s*:\s*"?([\d.]+)', html)]
        length = max((n for a, n in shown if any(installments.adds_up(a, n, x) for x in prices)), default=None)

        def make(node: dict, title: str, sku: str, list_price: float | None) -> Product | None:
            offer = node.get("offers") if isinstance(node.get("offers"), dict) else (node.get("offers") or [{}])[0]
            if not isinstance(offer, dict):
                return None
            in_stock = "InStock" in str(offer.get("availability", "InStock"))
            if not in_stock and not sold_out_too:
                return None
            try:
                price = float(offer.get("price") or 0)
            except (TypeError, ValueError):
                return None
            if price <= 0:
                return None
            title = clean_title(title)
            n = installments.months_for(monthly[sku], price) if sku in monthly else length
            return Product(
                installment=installments.encode(("فودافون", n)) if n else None,
                store=self.name, sku=sku, title=title, price=price, url=page_url,
                list_price=list_price if list_price and list_price > price else None,
                image=node.get("image") if isinstance(node.get("image"), str) else image,
                brand=guess_brand(title) or (brand_name.lower() if brand_name else None),
                category="mobiles" if looks_like_phone(title, price) else None, in_stock=in_stock,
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
