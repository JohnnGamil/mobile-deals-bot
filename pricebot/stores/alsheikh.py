"""Alsheikh Stores (alsheikhstores.com): phones, smart watches, earbuds and accessories.

A Shopify store like Dream 2000: the public catalog feed /products.json lists every
product and version, and robots.txt doesn't block it. Each version says whether the
customs tax is paid and which warranty it has, so the bot can state it exactly.
Used phones and repair services are left out: they aren't comparable with new ones.
"""
from __future__ import annotations

from .dream2000 import Dream2000

TAX_OPTIONS = ("الضريبة", "الضرائب", "الجمركية")
WARRANTY_OPTIONS = ("الضمان", "ضمان")


class AlSheikh(Dream2000):
    name = "alsheikh"
    label = "Alsheikh"
    base_url = "https://alsheikhstores.com"
    pages = 4
    priority_collections: list[str] = []               # about 400 products today; pages past the end come back empty
    min_interval = 2 * 3600

    def skip(self, item: dict) -> bool:
        kind = item.get("product_type") or ""
        title = item.get("title") or ""
        t = title.lower()
        return ("مستعمل" in kind or "مستعمل" in title or "used" in t or "صيانة" in kind
                or "مجدد" in title or "refurbished" in t)   # used and refurbished aren't comparable with new

    def kind_name(self, kind: str) -> str:
        # its accessories are phone accessories; the section rules need the full name
        return "إكسسوارات موبايل" if kind in ("إكسسوارات", "اكسسوارات", "كابلات الصوت والتلفزيون") else kind

    def is_phone_type(self, kind: str) -> bool:
        return "هواتف" in kind or "الهواتف" in kind or super().is_phone_type(kind)

    def variant_title(self, item: dict, variant: dict) -> str:
        parts = []
        for n, opt in enumerate(item.get("options") or [], 1):
            value = (variant.get(f"option{n}") or "").strip()
            name = opt.get("name") or ""
            if not value or value == "Default Title":
                continue
            if any(w in name for w in TAX_OPTIONS) or value in ("مدفوع", "غير مدفوع"):
                value = "غير مدفوع الضريبة" if "غير" in value else ("مدفوع الضريبة" if "مدفوع" in value else value)
            elif any(w in name for w in WARRANTY_OPTIONS) and "ضمان" not in value:
                value = f"ضمان {value}"
            elif "/" in value and value.replace("/", "").replace(" ", "").isdigit():
                a, b = (x.strip() for x in value.split("/", 1))
                value = f"{a}GB / {b}GB RAM" if int(a) >= int(b) else f"{b}GB / {a}GB RAM"
            parts.append(value)
        return (" - " + " / ".join(parts)) if parts else ""
