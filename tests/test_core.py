"""Offline tests: deal logic, alerts de-dup, scanner flow with a fake store.

Run:  python -m pytest -q   (or)   python tests/test_core.py
"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pricebot.config import Config
from pricebot.db import DB
from pricebot.deals import DAY, analyze
from pricebot.messages import deal_text, history_text
from pricebot.scanner import Scanner
from pricebot.stores import Product, Store
from pricebot.stores.base import parse_price


def P(price, lp=None, sku="X1"):
    return Product("amazon", sku, "سماعة بلوتوث تجربة", price, "https://www.amazon.eg/dp/X1", lp)


def test_parse_price():
    assert parse_price("‏114,880.00 جنيه") == 114880.0
    assert parse_price("جنيه ‎97,041.23‎") == 97041.23
    assert parse_price("٤٨ ج.م") == 48.0
    assert parse_price(None) is None


def test_no_deal_without_history():
    db = DB(":memory:")
    p = P(100, lp=300)
    db.record(p)
    d = analyze(db, p)
    assert not d.has_history and not d.is_deal(10)


def test_real_drop_and_fake_discount():
    db = DB(":memory:")
    now = int(time.time())
    for i, price in enumerate([500, 510, 495, 505]):
        db.record(P(price), now - (4 - i) * DAY)
    p = P(350, lp=900)            # store claims it was 900: never seen above 510
    db.record(p, now)
    d = analyze(db, p, now)
    assert d.has_history
    assert d.drop_vs_avg > 29 and d.is_deal(20) and d.is_all_time_low
    assert d.fake_discount
    text = deal_text(p, d)
    assert "خصم وهمي" in text and "أقل سعر" in text
    assert "📈" in history_text(p.title, db.history(p.key, 0))


def test_alert_dedup():
    db = DB(":memory:")
    assert db.should_alert(1, "k", 100)
    db.mark_alert(1, "k", 100)
    assert not db.should_alert(1, "k", 100)
    assert not db.should_alert(1, "k", 99.5)
    assert db.should_alert(1, "k", 90)


class FakeStore(Store):
    name = "amazon"
    label = "Fake"

    def __init__(self):
        super().__init__(None)
        self.price = 20000
        self.brand = "samsung"
        self.coupon = None

    def owns(self, url):
        return "amazon.eg" in url

    def _p(self):
        p = P(self.price)
        p.title, p.category, p.brand = "هاتف سامسونج جالاكسي A56 سعة 256 جيجابايت", "mobiles", self.brand
        if self.coupon:
            p.coupon, p.coupon_price = self.coupon
        return p

    async def crawl(self, target, pages):
        return [self._p()]

    async def fetch(self, url):
        return self._p()


def test_phone_filter_and_brand():
    from pricebot.stores import looks_like_phone
    from pricebot.stores.amazon import guess_brand, parse_coupon
    assert looks_like_phone("هاتف سامسونج جالاكسي A56 ثنائي الشريحة", 18000)
    assert looks_like_phone("هاتف إنفينيكس سمارت 20 مع شاحن، سعة 128", 8000)
    assert not looks_like_phone("جراب لهاتف سامسونج جالاكسي A56", 300)
    assert not looks_like_phone("جراب سيليكون لهاتف سامسونج جالاكسي S25 الترا فاخر", 2000)
    assert guess_brand("ابل آيفون 17 Pro Max") == "apple"
    assert guess_brand("هاتف قابل للطي من سامسونج") == "samsung"
    assert parse_coupon("وفّر 5% مع القسيمة", 1000) == ("وفّر 5% مع القسيمة", 950.0)
    assert parse_coupon("وفر 300 جنيه بالكوبون", 10000)[1] == 9700.0
    assert parse_coupon("شحن مجاني", 1000) == (None, None)


def test_crawl_flow():
    db = DB(":memory:")
    cfg = Config()
    cfg.crawl, cfg.channel_id = [("amazon", "x", 1)], ""
    cfg.favorite_brands, cfg.favorite_bonus = ["samsung"], 5
    sent = []

    async def notify(chat, p, d, reason):
        sent.append((chat, p.best_price, reason))

    store = FakeStore()
    sc = Scanner(cfg, db, {"amazon": store}, notify)
    db.ensure_user(7)                      # default min_drop 20 -> samsung 15
    db.ensure_user(8)
    db.set_user(8, stores="jumia")         # does not want Amazon

    async def run():
        now = int(time.time())
        for i in range(3):
            db.record(store._p(), now - (3 - i) * DAY)
        await sc.crawl_all()
        assert sent == []                  # no drop
        store.price = 16800                # -16%: below 20, above samsung's 15
        await sc.crawl_all()
        assert [c for c, _, _ in sent] == [7] and "⭐" in sent[0][2]
        await sc.crawl_all()
        assert len(sent) == 1              # de-duplicated
        store.brand = "oppo"               # same drop for a non-favorite: no alert
        db.con.execute("DELETE FROM alerts")
        await sc.crawl_all()
        assert len(sent) == 1
        store.brand, store.price = "samsung", 20000
        store.coupon = ("وفّر 25% مع القسيمة", 15000)
        await sc.crawl_all()
        assert "🎟️" in sent[-1][2] and sent[-1][1] == 15000
        assert sc.last_run["mobiles"] == 1
        top = sc.top_deals("samsung")
        assert top and top[0][0].brand == "samsung"

    asyncio.run(run())


def test_first_crawl_is_quiet():
    db = DB(":memory:")
    cfg = Config()
    cfg.crawl, cfg.channel_id = [("amazon", "x", 1)], ""
    sent = []

    async def notify(chat, p, d, reason):
        sent.append(reason)

    store = FakeStore()
    store.price = 10000
    sc = Scanner(cfg, db, {"amazon": store}, notify)
    db.ensure_user(7)

    async def crawl_with_claim(target, pages):
        p = store._p()
        p.list_price = 20000               # store claims -50%
        return [p]
    store.crawl = crawl_with_claim
    asyncio.run(sc.crawl_all())
    assert sent == []                      # empty database: only build history
    db.con.execute("DELETE FROM products")
    store.price = 9000
    asyncio.run(sc.crawl_all())
    assert sent == []                      # -55% claimed but nothing to verify it against
    other = store._p()
    other.store, other.sku, other.price = "jumia", "J1", 12000
    db.record(other)                       # same phone elsewhere costs 12,000: claim is real
    db.con.execute("DELETE FROM products WHERE store='amazon'")

    async def other(target, pages):
        p = store._p()
        p.sku, p.list_price = "NEW2", 20000
        return [p]
    store.crawl = other
    asyncio.run(sc.crawl_all())
    assert sent and ("🆕" in sent[0] or "أرخص" in sent[0])


def test_cross_store_and_tax():
    from pricebot.verify import model_key, tax_status
    assert model_key("samsung", "Samsung جالاكسي A37 ثنائي الشريحة سعة تخزين 256 جيجابايت رامات 8") == "samsung|a37|256"
    assert model_key("samsung", "Samsung Galaxy A37 5G,12GB_256GB, Dual SIM") == "samsung|a37|256"
    assert model_key("apple", "Apple iPhone 15 128GB Blue Tax Paid") == "apple|iphone15|128"
    assert model_key("infinix", "Infinix هاتف إنفينيكس سمارت 20 / Smart 20 128GB") == "infinix|smart20|128"
    assert tax_status("Apple iPhone 15 128GB Blue Tax Paid") == "paid"
    assert tax_status("ابل آيفون 17 | مدفوع الضريبة") == "paid"
    assert tax_status("iPhone 16 international version") == "unpaid"
    assert tax_status("Samsung Galaxy A16") is None
    db = DB(":memory:")
    sc = Scanner(Config(), db, {}, None)
    j = P(31010, lp=60000, sku="J"); j.store, j.category, j.brand = "jumia", "mobiles", "samsung"
    j.title = "Samsung جلاكسي A57 256 جيجابايت"
    n = P(30500, sku="N"); n.store, n.category, n.brand = "noon", "mobiles", "samsung"
    n.title = "Samsung Galaxy A57 256GB"
    db.record(j); db.record(n)
    d = analyze(db, j)
    assert d.claim_verified is False and sc.saving_pct(j, d) == 0   # -48% is fake: noon sells it cheaper
    text = deal_text(j, d)
    assert "مش حقيقي" in text and "الضريبة" in text and 'href=' in text


def test_top_and_coupon_groups():
    db = DB(":memory:")
    cfg = Config()
    sc = Scanner(cfg, db, {}, None)
    a = P(10000, sku="A"); a.category, a.brand, a.title = "mobiles", "oppo", "Oppo A5"
    b = P(9000, sku="B"); b.category, b.brand, b.title = "mobiles", "samsung", "Galaxy A16"
    b.coupon, b.coupon_price = "كوبون من نون: خصم 10%", 8100
    c = P(5000, lp=6000, sku="C"); c.category, c.brand, c.title = "mobiles", "xiaomi", "Redmi 15"
    for p in (a, b, c):
        db.record(p)
    top = sc.top_deals()
    assert [p.sku for p, _ in top] == ["B", "C"]   # 10% coupon beats an unverified 16.7% store claim
    groups = sc.coupon_groups()
    assert list(groups) == [("amazon", "كوبون من نون: خصم 10%")]
    db.ensure_user(1)
    got = []

    async def send(chat, store, coupon, phones):
        got.append((chat, coupon, len(phones)))
    assert asyncio.run(sc.send_coupon_digests(send)) == 1
    assert asyncio.run(sc.send_coupon_digests(send)) == 0   # not again the same day
    assert got == [(1, "كوبون من نون: خصم 10%", 1)]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
