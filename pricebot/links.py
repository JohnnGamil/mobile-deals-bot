"""Links that open the store itself, not the comparison site we read its price from.

Noon and (while Amazon refuses us) Amazon prices come from Pricena; Pricena's page is one more click
and its product id means nothing to the store (amazon.eg/dp/pz-38044879 is a dead page). These are
links for the user to click: the bot never opens them."""
from __future__ import annotations

import os
import re
from urllib.parse import quote_plus, urlencode

_ASIN = re.compile(r"\b(B0[A-Z0-9]{8})\b")
_NOISE = re.compile(r"\s*[-|،,(].*$")


def _query(title: str) -> str:
    words = _NOISE.sub("", title or "").split() or (title or "").split()
    return quote_plus(" ".join(words[:8]))


def _phone_words(title: str) -> str:
    """phones7 names a version in full ('Samsung Galaxy A57 8 GB RAM 256 GB Lilac'): kept whole, colour and all,
    so each version has a link of its own; an iPhone's RAM goes, no store writes it."""
    title = re.sub(r"(\d+) (GB|TB)\b", r"\1\2", title or "")
    if re.match(r"\s*(?:apple\s+)?iphone\b", title, re.I):
        title = re.sub(r"\s*\d+GB RAM\b", "", title)
    return quote_plus(" ".join(title.split()))


def direct_url(store: str, url: str | None, title: str | None) -> str | None:
    if url and "phones7.com" in url and title:      # its link opens phones7 first, without our code
        if store == "noon":
            return f"https://www.noon.com/egypt-ar/search/?q={_phone_words(title)}"
        if store == "amazon":
            return f"https://www.amazon.eg/s?k={_phone_words(title)}"
    if not url or "pricena.com" not in url:
        return url
    if store == "amazon":
        m = _ASIN.search(title or "")
        return f"https://www.amazon.eg/dp/{m.group(1)}" if m else f"https://www.amazon.eg/s?k={_query(title)}"
    if store == "noon":
        return f"https://www.noon.com/egypt-ar/search/?q={_query(title)}"
    return url


def is_made_link(url: str | None) -> bool:
    """A link we built for the user (a store search, noon): answered from what we already know, never fetched."""
    return bool(url) and ("amazon.eg/s?k=" in url or "noon.com/" in url)


# Jumia Force (Jumia's affiliate programme): the owner's links. A product link made in the Jumia Force
# dashboard is a short jmia.io link that redirects to exactly the link `jumia_link` builds: Jumia's
# app-link service (adj.st) carrying the owner's id, then the product page with the same id in its
# query. Building it here gives every Jumia product the owner's code without making each link by hand.
# Set JFORCE_ID empty to turn it off.
JFORCE_ID = os.getenv("JFORCE_ID", "a644b2dc-85e3-4c7a-a7c9-2e6c1fe1b3ef")
JFORCE_TRACKER = os.getenv("JFORCE_TRACKER", "1hao9f64_1heefw7z")
_JUMIA_PAGE = re.compile(r"^https://www\.jumia\.com\.eg/[^?#]+\.html")
_JUMIA_SKU = re.compile(r"^(?=.*[A-Z])[A-Z0-9]{12,24}$")


def jumia_link(url: str, sku: str | None = None) -> str:
    m = _JUMIA_PAGE.match(url or "")
    if not JFORCE_ID or not m:
        return url
    label = f"casid*{JFORCE_ID}^type*jforce"
    query = {"utm_source": "JFORCE", "utm_medium": "JF_Affiliate", "utm_campaign": "JF_Affiliate_EG", "adj_label": label}
    if not (sku and _JUMIA_SKU.match(sku)):    # no Jumia SKU known: the product page with the code is enough
        return m.group(0) + "?" + urlencode(query)
    page = m.group(0) + "?" + urlencode(query, safe="*^")   # inside the app link, written as Jumia writes it
    deep = f"jumia://eg/d/{sku}?" + urlencode({"adj_label": label}, safe="*^")
    return (f"https://aal4.adj.st/eg/d/{sku}?" + urlencode({
        "adjust_t": JFORCE_TRACKER, "adjust_campaign": "JF_Affiliate_EG",
        "adjust_deeplink": deep, "adjust_redirect": page}))


# noon Affiliates: the owner's code. A link made in the noon Affiliates dashboard (s.noon.com/...) lands on
# the noon page with exactly these three parameters, and noon Egypt's search pages keep them, so every noon
# link we give out (all are noon Egypt pages: search pages, the home page) carries the owner's code.
# Set NOON_AFF_ID empty to turn it off.
NOON_AFF_ID = os.getenv("NOON_AFF_ID", "AFF905e50fafe7a")
NOON_AFF_SOURCE = os.getenv("NOON_AFF_SOURCE", "C1000264L")
NOON_AFF_CAMPAIGN = os.getenv("NOON_AFF_CAMPAIGN", "CMP2ce0b63a6a1anoon")
_NOON_PAGE = re.compile(r"^https://www\.noon\.com/egypt-(?:ar|en)/")


def noon_link(url: str) -> str:
    if not NOON_AFF_ID or not _NOON_PAGE.match(url or "") or "utm_medium=" in url:
        return url
    base, _, frag = url.partition("#")
    sep = "&" if "?" in base else "?"
    code = urlencode({"utm_source": NOON_AFF_SOURCE, "utm_medium": NOON_AFF_ID, "utm_campaign": NOON_AFF_CAMPAIGN})
    return base + sep + code + ("#" + frag if frag else "")


# The owner's own noon coupon (made in the noon Affiliates dashboard, Everyday Campaign, ends 30 Apr 2027).
# noon's everyday coupons all give the same thing: 10% (about 50 EGP at most) for a new customer, 5% for a
# returning one. The ones on coupon sites (33AA, OM30, ...) are other affiliates' codes, and a coupon wins
# the commission over a link, so where a code of exactly that kind would be shown, the owner's is shown
# instead: same saving for the user. A code that saves more (a bank offer, a bigger percent, a higher cap)
# is still shown as it is. Set NOON_COUPON empty to turn it off.
BANK_ONLY = re.compile(r"بنك|بكارت|بطاق|bank|card|cib|nbe|qnb|hsbc|aaib|visa|master|valu|فاليو", re.I)
NOON_COUPON = os.getenv("NOON_COUPON", "MOBEG")
NOON_COUPON_LINE = "كوبون من نون: خصم 10% (أقصى توفير 50 ج.م)"     # as every other noon product has it: one coupon
NOON_COUPON_DETAILS = "خصم 10% حتى 50 جنيه لأول طلب، و5% للعميل القديم"
_NOT_EVERYDAY = re.compile(r"بنك|bank|cib|qnb|nbe|فيزا|visa|master|valu|فاليو|سوبر ?ماركت|supermarket|grocery|بقالة|منتجات", re.I)


def everyday_noon(text: str) -> bool:
    """A noon code that only gives the everyday 10% (cap 75 EGP or less): one the owner's code can stand for."""
    text = text or ""
    if not re.search(r"(?<![\d.])10\s*%", text) or re.search(r"(?<![\d.])(?:1[1-9]|[2-9]\d)\s*%", text):
        return False
    if _NOT_EVERYDAY.search(text):
        return False
    caps = [float(m.group(1).replace(",", "")) for m in re.finditer(r"(?:حتى|أقصى توفير|up to|max(?:imum)?(?: discount)?)\s*(?:EGP|LE)?\s*(\d[\d,]*)", text, re.I)]
    return all(c <= 75 for c in caps)


# Amazon.eg Associates: the owner's Tracking ID (like name-21), read from AMAZON_TAG; no ID, plain links.
_AMAZON_PAGE = re.compile(r"^https://www\.amazon\.eg/(?:(?:-/[a-z]{2}/)?(?:[^/?#]+/)?dp/|s\?)")


def amazon_link(url: str) -> str:
    tag = os.getenv("AMAZON_TAG", "").strip()
    if not tag or not _AMAZON_PAGE.match(url or "") or re.search(r"[?&]tag=", url):
        return url
    return url + ("&" if "?" in url else "?") + urlencode({"tag": tag})


def own_coupon(store: str, coupon: str | None) -> str | None:
    """A product's coupon line with the owner's noon code in place of another affiliate's everyday one."""
    if not NOON_COUPON or store != "noon" or not coupon or " — الكود: " not in coupon:
        return coupon
    text, _, code = coupon.partition(" — الكود: ")
    if "phones7" in text:            # phones7's own code, no saving written: the owner's, with what it really gives
        return f"{NOON_COUPON_LINE} — الكود: {NOON_COUPON}"
    if code == NOON_COUPON or not everyday_noon(text):
        return coupon
    return f"{text} — الكود: {NOON_COUPON}"


def shop(x) -> str:
    """The link a user clicks to buy: a product row, a Product or a plain URL; Jumia, noon and Amazon links carry the code."""
    if isinstance(x, str):
        return amazon_link(noon_link(jumia_link(x)))
    if hasattr(x, "url"):
        url, sku = x.url, getattr(x, "sku", None)
    else:
        keys = x.keys()
        url, sku = x["url"], (x["sku"] if "sku" in keys else None)
    return amazon_link(noon_link(jumia_link(url, sku))) if url else url
