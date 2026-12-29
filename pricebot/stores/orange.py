"""Orange Egypt e-shop (eshop.orange.eg): phones, tablets, accessories, TVs, laptops, appliances.

robots.txt on eshop.orange.eg allows everything ("Disallow:" with nothing after it). The pages are
drawn in the browser from the shop's own public catalog API, which the bot reads the same way:
  Products/GetFilterProducts   a page of 50 products: cash price, "was" price, stock, and the
                               installment the shop offers (monthly x months)
  Products/GetProductDetails   one product with every storage/colour version and its own price
Phones are read version by version (each storage has its own price); everything else from the list.
The listing's installment counts as interest free only when monthly x months is the cash price.
"""
from __future__ import annotations

import json
import time
from urllib.parse import quote

from .. import installments
from .amazon import guess_brand
from .base import Product, Store, looks_like_phone

SHOP = "https://eshop.orange.eg"
API = SHOP + "/api/CatalogAPI"
PHONES_CATEGORY = 1033
PAGE_SIZE = 50
CATEGORY_NAMES = {"smart-phones": "mobiles", "tablets": "تابلت", "smart-tvs": "تلفزيونات", "laptops": "لابتوب وكمبيوتر"}


def _amount(node) -> float | None:
    try:
        v = float(((node or {}).get("Price") or node or {}).get("Amount") or 0)
    except (TypeError, ValueError, AttributeError):
        return None
    return v or None


def _plan(item: dict, price: float, lengths=()) -> tuple | None:
    """The listing's plan (monthly x months) when it adds up to the price; the shorter interest-free lengths the
    shop offers come with it, e.g. ("أورنج", 24, (6, 12, 18, 24))."""
    inst = item.get("InstallmentPrice") or {}
    try:
        monthly, months = float(inst.get("Price") or 0), int(inst.get("Month") or 0)
    except (TypeError, ValueError):
        return None
    if monthly and months and installments.adds_up(monthly, months, price):
        per = []
        for n, m in getattr(lengths, "per", ()):
            fits = [x for x in getattr(m, "all", ()) or (int(m),) if x <= months]
            if fits:                               # a bank with 24 months only gives nothing on a 12-month item
                per.append((n, installments.Months(fits)))
        per = tuple(sorted(per, key=lambda x: (-x[1], x[0])))
        name = "، ".join([n for n, m in per if m == months][:3]) or "أورنج"
        return (name, months, tuple(sorted({m for m in lengths if m <= months} | {months})), per)
    return None


_PROVIDERS = {"orange taqseet": "تقسيط أورنج", "cib": "CIB", "national bank of egypt": "البنك الأهلي",
              "nbk": "بنك الكويت الوطني", "banque misr": "بنك مصر", "adib": "أبوظبي الإسلامي",
              "kfh": "بيت التمويل الكويتي", "bank nxt": "بنك نكست", "emirates nbd": "الإمارات دبي الوطني",
              "suez canal bank": "بنك قناة السويس", "valu": "فاليو", "tru": "ترو", "forsa": "فرصة", "seven": "Seven",
              "klivvr": "كليفر", "halan": "حالًا", "souhoola": "سهولة", "qnb": "QNB", "adcb": "أبوظبي التجاري"}


class Lengths(set):
    """The shop's interest-free lengths, with each bank's / company's longest one in .per."""
    per: tuple = ()


def zero_lengths(data: dict) -> Lengths:
    """Installments/GetProductDetailsInstallments: every length some provider offers with 0 fees and 0 interest."""
    out, given = Lengths(), {}
    for group in (data or {}).values():
        for prov in group if isinstance(group, list) else []:
            title = (prov.get("Title") or "").strip()
            name = _PROVIDERS.get(title.lower(), title) or "أورنج"
            for d in prov.get("Durations") or []:
                try:
                    if float(d.get("AdminFees") or 0) == 0 and float(d.get("Interest") or 0) == 0:
                        m = int(d.get("Months"))
                        out.add(m)
                        given.setdefault(name, set()).add(m)
                except (TypeError, ValueError):
                    continue
    out.per = tuple(sorted(((n, installments.Months(ms)) for n, ms in given.items()), key=lambda x: (-x[1], x[0])))
    return out


def product_url(se_name: str, crumbs) -> str:
    """The shop's working address is /ar/<category>/p/<name> (the bare /ar/<name> is refused by its firewall)."""
    cat = next((c.get("SeName") for c in crumbs or [] if c.get("SeName") and c.get("SeName") != se_name), None)
    return f"{SHOP}/ar/{cat}/p/{se_name}" if cat else f"{SHOP}/ar/smart-phones/p/{se_name}"


class Orange(Store):
    name = "orange"
    label = "Orange"
    min_delay = 3.0
    max_delay = 6.0
    PHONES_PER_RUN = 35

    def __init__(self, client, contact: str):
        super().__init__(client)
        self.user_agent = f"PriceBotEG/1.0 (personal price-alert bot; +{contact})"
        self._pages = 19
        self._phone_cursor = 0
        self._read_all = False
        self._lengths: tuple[float, set[int]] = (0.0, Lengths())

    async def lengths(self) -> set[int]:
        """The shop's interest-free lengths, read at most every 6 hours."""
        at, got = self._lengths
        if time.time() - at > 6 * 3600:
            try:
                data = json.loads(await self._get(f"{API}/Installments/GetProductDetailsInstallments"))
                got = zero_lengths(data.get("Data") or {})
            except Exception:
                got = got or Lengths()
            self._lengths = (time.time(), got)
        return got

    def headers(self) -> dict:
        return {**super().headers(), "Accept": "application/json"}

    def owns(self, url: str) -> bool:
        return "orange.eg" in url

    async def search(self, query: str) -> list[Product]:
        return []

    def priority(self) -> list[tuple[str, int]]:
        return [("phones", 1)]       # phones every run, version by version; the rest in the rotation

    async def plan(self) -> list[tuple[str, int]]:
        return [(f"all|{n}", 1) for n in range(1, self._pages + 1)]

    async def _list(self, page: int, category: int | None = None) -> dict:
        q = f"CategoryId={category}" if category else "AllProductsInAllCats=true"
        data = json.loads(await self._get(f"{API}/Products/GetFilterProducts?{q}&PageNumber={page}&PageSize={PAGE_SIZE}"))
        return data.get("Data") or {}

    async def crawl(self, target: str, pages: int) -> list[Product]:
        if target == "phones":
            return await self._phones()
        page = int(target.split("|")[1])
        lengths = await self.lengths()
        data = await self._list(page)
        if data.get("TotalPages"):
            self._pages = max(1, min(40, int(data["TotalPages"])))
        return [p for p in self.parse_listing(data.get("Products") or [], lengths) if p.category != "mobiles"]

    async def _phones(self) -> list[Product]:
        """The phone list (2 pages), then the versions of a share of the phones (all of them on the first run)."""
        items = []
        for page in range(1, 6):
            data = await self._list(page, PHONES_CATEGORY)
            items += data.get("Products") or []
            if page >= int(data.get("TotalPages") or 1):
                break
        if not items:
            return []
        lengths = await self.lengths()
        if not self._read_all:
            self._read_all, share = True, items
        else:
            start = self._phone_cursor % len(items)
            share = (items[start:start + self.PHONES_PER_RUN]
                     + items[:max(0, start + self.PHONES_PER_RUN - len(items))])
            self._phone_cursor = start + len(share)
        out = []
        for it in share:
            plan = _plan(it, _amount(it.get("CashPrice")) or 0, lengths)
            try:
                detail = json.loads(await self._get(f"{API}/Products/GetProductDetails?seName={quote(it['SEName'])}"))
            except Exception:
                continue
            out += self.parse_details(detail.get("Data") or {}, plan)
        return out

    def parse_listing(self, items: list[dict], lengths=()) -> list[Product]:
        out = []
        for it in items:
            price = _amount(it.get("CashPrice"))
            name = (it.get("Name") or "").strip()
            if not price or not name or not it.get("SEName"):
                continue
            crumbs = [c.get("SeName") for c in it.get("Breadcrumb") or []]
            category = next((CATEGORY_NAMES[c] for c in crumbs if c in CATEGORY_NAMES), None)
            if category is None and looks_like_phone(name, price):
                category = "mobiles"
            was = _amount((it.get("CashPrice") or {}).get("OldPrice"))
            images = it.get("Images") or []
            out.append(Product(
                store=self.name, sku=str(it.get("Id")), title=name, price=price, url=product_url(it["SEName"], it.get("Breadcrumb")),
                list_price=was if was and was > price else None, image=images[0].get("Url") if images else None,
                brand=guess_brand(name), category=category, in_stock=bool(it.get("IsAvailableForAddToCart", True)),
                installment=installments.encode(_plan(it, price, lengths)),
            ))
        return out

    def parse_details(self, d: dict, plan: tuple[str, int] | None = None) -> list[Product]:
        """One product per storage (the cheapest colour that can be bought), named with its storage."""
        name = (d.get("Name") or "").strip()
        if not name or not d.get("SeName"):
            return []
        values = {v["Id"]: (a.get("Name") or "", v.get("Name") or "") for a in d.get("Attributes") or []
                  for v in a.get("Values") or []}
        url = product_url(d["SeName"], d.get("Breadcrumb"))
        images = d.get("Images") or []
        image = images[0].get("Url") if images else None
        best: dict[str, Product] = {}
        for c in d.get("Combinations") or []:
            price = _amount(c.get("Price"))
            if not price:
                continue
            picked = [values.get(x.get("AttributeValueId"), ("", "")) for x in c.get("AttributeValues") or []]
            storage = next((v for a, v in picked if "storage" in a.lower() or "سعة" in a or "GB" in v or "TB" in v), "")
            title = f"{name} {storage}".strip()
            was = _amount(c.get("OldPrice"))
            p = Product(store=self.name, sku=f"{d.get('Id')}-{storage or c.get('Id')}", title=title, price=price, url=url,
                        list_price=was if was and was > price else None, image=image, brand=guess_brand(name),
                        category="mobiles" if looks_like_phone(title, price) or price >= 1500 else None,
                        in_stock=bool(c.get("IsAvailable")), installment=installments.encode(plan))
            old = best.get(storage)
            if old is None or (p.in_stock, -p.price) > (old.in_stock, -old.price):
                best[storage] = p
        if not best:                       # no versions: the product's own price
            price = _amount(d.get("Price"))
            if price:
                best[""] = Product(store=self.name, sku=str(d.get("Id")), title=name, price=price, url=url,
                                   image=image, brand=guess_brand(name),
                                   category="mobiles" if looks_like_phone(name, price) else None,
                                   in_stock=bool(d.get("InStock")), installment=installments.encode(plan))
        return list(best.values())

    async def fetch(self, url: str) -> Product | None:
        """A pasted link: https://eshop.orange.eg/ar/<name> (or .../p/<name>)."""
        found = await self.fetch_versions(url)
        live = [p for p in found if p.in_stock] or found
        return min(live, key=lambda p: p.price) if live else None

    async def fetch_versions(self, url: str) -> list[Product]:
        se = url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
        if not se:
            return []
        d = (json.loads(await self._get(f"{API}/Products/GetProductDetails?seName={quote(se)}")) or {}).get("Data") or {}
        return self.parse_details(d)

    def parse_product(self, html: str, url: str) -> Product | None:
        try:
            found = self.parse_details((json.loads(html) or {}).get("Data") or {})
        except ValueError:
            return None
        return min(found, key=lambda p: p.price) if found else None
