"""Checks that make a deal trustworthy.

1. Cross-store check: the same phone (brand + model + storage) on the other
   stores. A store's "was 60,000, now 31,010 (-48%)" means nothing if the same
   phone sells for 31,000 everywhere; it means a lot if others sell it for 38,000.
2. Tax status: Egypt charges customs on imported phones, so whether a listing is
   "مدفوع الضريبة" matters. Stores rarely say it, so we only report what the
   listing actually states, and say "not stated" otherwise.
"""
from __future__ import annotations

import re
import time

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

_SERIES = re.compile(
    r"\b(redmi note|note|smart|hot|spark|camon|pop|zero|nord|reno|find x|magic|nova|edge|pixel)\s*(\d{1,3}[a-z]?)\b")
_IPHONE = re.compile(r"(?:iphone|ايفون|آيفون)\s*(\d{1,2})\s*(pro max|pro|plus|air|mini|e)?")
_MODEL = re.compile(r"\b([a-z]{1,2}\d{1,3}[a-z]{0,2})\b")
_NOT_MODEL = re.compile(r"^(\d|[45]g$|gb$|mah$|hz$|ip\d|usb|nfc|lte|sim|esim)")
_STORAGE = re.compile(r"(\d{2,4})\s*(?:gb|g\b|جيجا|جيجابايت|جيجا بايت)")
_STORAGE_SIZES = {32, 64, 128, 256, 512, 1024}

TAX_PAID = re.compile(r"مدفوع(?:ة)?\s*ال?ضريب|ضريبة مدفوعة|tax[\s-]*paid|customs[\s-]*paid|مدفوع الجمارك", re.I)
TAX_UNPAID = re.compile(r"غير مدفوع|بدون ضريب|نسخة دولية|إصدار دولي|international version|global version|not tax", re.I)


def model_key(brand: str | None, title: str) -> str | None:
    """'Samsung جالاكسي A37 ... 256 جيجابايت' -> 'samsung|a37|256'"""
    if not brand:
        return None
    t = title.lower().translate(_ARABIC_DIGITS)
    model = None
    m = _IPHONE.search(t)
    if m:
        model = "iphone" + m.group(1) + (m.group(2) or "").replace(" ", "")
    if model is None:
        m = _SERIES.search(t)
        if m:
            model = m.group(1).replace(" ", "") + m.group(2)
    if model is None:
        for tok in _MODEL.findall(t):
            if not _NOT_MODEL.match(tok):
                model = tok
                break
    if model is None:
        return None
    sizes = [int(s) for s in _STORAGE.findall(t) if int(s) in _STORAGE_SIZES and int(s) >= 32]
    storage = max(sizes) if sizes else 0
    return f"{brand.lower()}|{model}|{storage}"


def tax_status(title: str) -> str | None:
    """'paid' / 'unpaid' when the listing says so, else None."""
    if TAX_UNPAID.search(title):
        return "unpaid"
    if TAX_PAID.search(title):
        return "paid"
    return None


def other_stores(db, store: str, key: str | None, max_age: int = 12 * 3600) -> list[tuple[str, float, str]]:
    """Cheapest current price of the same phone on each other store: [(store, price, url)]."""
    if not key or key.endswith("|0"):
        return []   # storage unknown: comparing would mix 128GB and 512GB versions
    rows = db.con.execute(
        "SELECT store, MIN(last_price) AS price, url FROM products "
        "WHERE model_key=? AND store<>? AND last_seen>=? GROUP BY store",
        (key, store, int(time.time()) - max_age),
    ).fetchall()
    return [(r["store"], r["price"], r["url"]) for r in rows]


def same_store_min(db, store: str, key: str | None, max_age: int = 12 * 3600) -> float | None:
    """Cheapest price of the same phone (any colour) on the same store."""
    if not key:
        return None
    row = db.con.execute(
        "SELECT MIN(last_price) FROM products WHERE model_key=? AND store=? AND last_seen>=?",
        (key, store, int(time.time()) - max_age),
    ).fetchone()
    return row[0] if row else None
