"""Amazon.eg adapter: search results pages and product pages."""
from __future__ import annotations

import re
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from .base import PARSER, Product, Store, looks_like_phone, parse_price

BASE = "https://www.amazon.eg"
_ASIN_RE = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})")
_COUPON_RE = re.compile(r"(قسيمة|القسيمة|كوبون|coupon|رمز الخصم|promo code|promotion)", re.I)
_CARD_ONLY = re.compile(r"بطاق|كارت|card|cib|nbe|qnb|hsbc|aaib|بنك|bank|visa|master|signature|swype|valu|فاليو", re.I)
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[%٪]")
BRANDS = {
    "samsung": r"samsung|سامسونج|جالاكسي|جلاكسي|galaxy",
    "apple": r"apple|iphone|ايفون|آيفون|(?<![\u0600-\u06FF])ابل",
    "xiaomi": r"xiaomi|شاومي|شاومى|redmi|ريدمي|poco|بوكو",
    "oppo": r"oppo|اوبو|أوبو",
    "realme": r"realme|ريلمي",
    "honor": r"honor|هونر|اونر",
    "infinix": r"infinix|انفينكس|إنفينيكس|انفينيكس",
    "vivo": r"vivo|فيفو",
    "tecno": r"tecno|تكنو",
    "nokia": r"nokia|نوكيا",
    "motorola": r"motorola|موتورولا",
    "huawei": r"huawei|هواوي",
}
_BRAND_RES = {b: re.compile(rx, re.I) for b, rx in BRANDS.items()}


def guess_brand(title: str) -> str | None:
    head = title[:60]
    return next((b for b, rx in _BRAND_RES.items() if rx.search(head)), None)


def parse_coupon(text: str, price: float) -> tuple[str | None, float | None]:
    """'وفّر 5% مع القسيمة' -> ('وفّر 5% مع القسيمة', price*0.95)"""
    if not _COUPON_RE.search(text) or _CARD_ONLY.search(text):
        return None, None      # '25% discount with CIB SWYPE cards': only for that bank's card holders
    snippet = text.strip()[:80]
    m = _PCT_RE.search(text)
    if m and 0 < float(m.group(1)) < 90:
        return snippet, round(price * (1 - float(m.group(1)) / 100), 2)
    amount = parse_price(text)
    if amount and 0 < amount < price * 0.9:
        return snippet, round(price - amount, 2)
    return snippet, None


def asin_from_url(url: str) -> str | None:
    m = _ASIN_RE.search(url)
    return m.group(1) if m else None


class Amazon(Store):
    name = "amazon"
    label = "Amazon.eg"
    # Amazon shows its robot check to a home connection that asks too often (it did at ~210 pages an hour).
    # So: one pass an hour, a quarter-minute between pages, about 20 pages a pass. When it still refuses, the
    # pause doubles (base.Store) and Amazon's prices come from Pricena meanwhile (scanner.amazon_from_pricena).
    min_interval = 55 * 60
    min_delay = 10.0
    max_delay = 20.0
    budget_factor = 0.75

    def __init__(self, client, affiliate_tag: str | None = None):
        super().__init__(client)
        self.tag = affiliate_tag

    def owns(self, url: str) -> bool:
        return "amazon.eg" in url or "amzn.eu" in url or "amzn.to" in url

    def is_challenge(self, r) -> bool:
        t = r.text
        return len(t) < 20000 and ("bm-verify" in t or "captcha" in t.lower() or "/_sec/" in t)

    async def crawl(self, target: str, pages: int) -> list[Product]:
        """target: a search phrase, e.g. 'هاتف سامسونج جالاكسي' or 'قلاية هوائية'."""
        out: list[Product] = []
        for page in range(1, pages + 1):
            html = await self._get(f"{BASE}/s?k={quote_plus(target)}&page={page}&language=ar_AE")
            items = self.parse_search(html)
            out += items
            if len(items) < 10:
                break
        return out

    def product_url(self, asin: str) -> str:
        return f"{BASE}/dp/{asin}"

    def affiliate_url(self, product: Product) -> str:
        if product.sku.startswith("pz-"):          # a price Pricena listed: its link was made from the title
            url = product.url
            return f"{url}?tag={self.tag}" if self.tag and "/dp/" in url else url
        url = self.product_url(product.sku)
        return f"{url}?tag={self.tag}" if self.tag else url

    async def search(self, query: str) -> list[Product]:
        html = await self._get(f"{BASE}/s?k={quote_plus(query)}&language=ar_AE")
        return self.parse_search(html)

    def parse_search(self, html: str) -> list[Product]:
        soup = BeautifulSoup(html, PARSER)
        out: list[Product] = []
        for it in soup.select('div[data-component-type="s-search-result"]'):
            asin = it.get("data-asin")
            title_el = it.select_one("h2")
            price_el = it.select_one("span.a-price:not(.a-text-price) span.a-offscreen")
            if not (asin and title_el and price_el):
                continue
            price = parse_price(price_el.get_text())
            if not price:
                continue
            was_el = it.select_one("span.a-price.a-text-price span.a-offscreen")
            img = it.select_one("img.s-image")
            title = title_el.get_text(" ", strip=True)
            coupon, coupon_price = None, None
            for el in it.select(".s-coupon-unclipped, .s-coupon-clipped, span.a-color-base, span.a-size-base"):
                coupon, coupon_price = parse_coupon(el.get_text(" ", strip=True), price)
                if coupon:
                    break
            out.append(Product(
                store=self.name, sku=asin,
                title=title,
                price=price,
                list_price=parse_price(was_el.get_text()) if was_el else None,
                url=self.product_url(asin),
                image=img.get("src") if img else None,
                brand=guess_brand(title),
                category="mobiles" if looks_like_phone(title, price) else None,
                coupon=coupon, coupon_price=coupon_price,
            ))
        return out

    async def fetch(self, url: str) -> Product | None:
        asin = asin_from_url(url)
        if not asin:
            # short links (amzn.eu / amzn.to) redirect to the real page
            r = await self.client.get(url, follow_redirects=True, timeout=30)
            asin = asin_from_url(str(r.url))
            if not asin:
                return None
        html = await self._get(self.product_url(asin) + "?language=ar_AE")
        return self.parse_product(html, asin)

    def parse_product(self, html: str, asin: str) -> Product | None:
        soup = BeautifulSoup(html, PARSER)
        title = soup.select_one("#productTitle")
        price_el = (
            soup.select_one("#corePrice_feature_div span.a-price:not(.a-text-price) span.a-offscreen")
            or soup.select_one("span.priceToPay span.a-offscreen")
            or soup.select_one("#corePriceDisplay_desktop_feature_div span.a-price:not(.a-text-price) span.a-offscreen")
        )
        price = parse_price(price_el.get_text()) if price_el else None
        if title and not price and not soup.select_one("#add-to-cart-button, #buy-now-button"):
            # the product page itself, with no price and no way to order it ("شاهد كل خيارات الشراء" at most):
            # not sold now. A captcha or a block page has no #productTitle, so it never lands here.
            return Product(store=self.name, sku=asin, title=title.get_text(" ", strip=True), price=0.0,
                           url=self.product_url(asin), in_stock=False)
        if not (title and price):
            return None  # captcha, or layout change
        was = soup.select_one("#corePriceDisplay_desktop_feature_div span.a-price.a-text-price span.a-offscreen")
        img = soup.select_one("#landingImage")
        seller = soup.select_one("#merchantInfoFeature_feature_div .offer-display-feature-text-message")
        coupon, coupon_price = None, None
        for el in soup.select("#promoPriceBlockMessage_feature_div, #couponBadgeRegularVpc, "
                              "[id^=couponText], #applicable_promotion_list_sec, .promoPriceBlockMessage"):
            coupon, coupon_price = parse_coupon(el.get_text(" ", strip=True), price)
            if coupon:
                break
        t = title.get_text(" ", strip=True)
        return Product(
            store=self.name, sku=asin,
            title=t,
            price=price,
            list_price=parse_price(was.get_text()) if was else None,
            url=self.product_url(asin),
            image=(img.get("data-old-hires") or img.get("src")) if img else None,
            seller=seller.get_text(" ", strip=True) if seller else None,
            brand=guess_brand(t),
            category="mobiles" if looks_like_phone(t, price) else None,
            coupon=coupon, coupon_price=coupon_price,
        )
