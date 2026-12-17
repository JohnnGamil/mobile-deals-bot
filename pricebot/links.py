"""Links that open the store itself, not the comparison site we read its price from.

Noon and (while Amazon refuses us) Amazon prices come from Pricena; Pricena's page is one more click
and its product id means nothing to the store (amazon.eg/dp/pz-38044879 is a dead page). These are
links for the user to click: the bot never opens them."""
from __future__ import annotations

import re
from urllib.parse import quote_plus

_ASIN = re.compile(r"\b(B0[A-Z0-9]{8})\b")
_NOISE = re.compile(r"\s*[-|،,(].*$")


def _query(title: str) -> str:
    words = _NOISE.sub("", title or "").split() or (title or "").split()
    return quote_plus(" ".join(words[:8]))


def direct_url(store: str, url: str | None, title: str | None) -> str | None:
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
