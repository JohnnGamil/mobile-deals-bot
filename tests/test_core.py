"""Offline tests: deal logic, alerts de-dup, scanner flow with a fake store.

Run:  python -m pytest -q   (or)   python tests/test_core.py
"""
import asyncio
import dataclasses
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import os as _os
_os.environ["WEBAPP_DIR"] = ""      # tests never write the Mini App's data
from pricebot.config import Config
from pricebot.db import DB
from pricebot.deals import DAY, analyze
from pricebot.messages import deal_text, history_text
from pricebot.scanner import Scanner
from pricebot.stores import STORE_LABELS, Product, Store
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
    sc.HOT_PER_DAY = 0                     # the ordinary alerts; the loud ones have a test of their own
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
    assert "مش حقيقي" in text and "الضريبة" not in text and 'href=' in text


def test_top_and_coupon_groups():
    db = DB(":memory:")
    cfg = Config()
    sc = Scanner(cfg, db, {}, None)
    a = P(10000, sku="A"); a.category, a.brand, a.title = "mobiles", "oppo", "Oppo A5"
    b = P(9000, sku="B"); b.category, b.brand, b.title = "mobiles", "samsung", "Galaxy A16 128GB"
    b.coupon, b.coupon_price = "كوبون من نون: خصم 10%", 8100
    c = P(5000, lp=6000, sku="C"); c.category, c.brand, c.title = "mobiles", "xiaomi", "Redmi 15 256GB"
    for p in (a, b, c):
        db.record(p)
    top = sc.top_deals()
    assert [p.sku for p, _ in top] == ["B"]        # C is 16.7% off by the store's word alone: no deal
    e = P(5000, lp=9000, sku="E"); e.category, e.brand, e.title = "mobiles", "infinix", "Infinix Hot 70"
    db.record(e)
    assert "E" not in [p.sku for p, _ in sc.top_deals()]      # storage not written: not a "top deal"
    db.con.execute("DELETE FROM products WHERE key LIKE '%:E'"); db.con.commit()
    groups = sc.coupon_groups()
    assert list(groups) == [("amazon", "كوبون من نون: خصم 10%")]
    db.ensure_user(1)
    got = []

    async def send(chat, store, coupon, phones):
        got.append((chat, coupon, len(phones)))
    assert asyncio.run(sc.send_coupon_digests(send)) == 1
    assert asyncio.run(sc.send_coupon_digests(send)) == 0   # not again the same day
    assert got == [(1, "كوبون من نون: خصم 10%", 1)]


def _prod(store, sku, title, price, list_price=None, category=None):
    return Product(store=store, sku=sku, title=title, price=price, url=f"https://{store}.test/{sku}",
                   list_price=list_price, category=category)


def test_catalog_brand_section_and_key():
    from pricebot.catalog import normalize_brand, section_for, query_terms, matches
    from pricebot.verify import generic_key
    assert normalize_brand("انفنكس") == "infinix" and normalize_brand(None, "Galaxy A55") == "samsung"
    assert normalize_brand(None, "تكييف شارب 1.5 HP بارد") == "sharp"          # HP here is horsepower
    assert section_for("ثلاجة توشيبا 18 قدم نوفروست") == "ثلاجات وديب فريزر"
    assert section_for("شاشة سامسونج 55 بوصة") == "تلفزيونات"
    assert generic_key("samsung", "شاشة سامسونج 55 بوصة UA55DU7000UXEG") == "samsung|ua55du7000uxeg"
    assert generic_key("x", "قلاية 2200 وات 9.5 لتر 128GB") is None              # units are not models
    assert matches("سامسونج جالكسي A55 سعة 256 جيجا", query_terms("samsung a55 256"))
    assert not matches("سامسونج جالكسي A35", query_terms("samsung a55"))


def test_search_and_price_stats():
    db = DB(":memory:")
    now = int(time.time())
    db.record(_prod("jumia", "1", "ثلاجة توشيبا 16 قدم نوفروست GR-RT500", 21000), now - 3 * DAY)
    db.record(_prod("jumia", "1", "ثلاجة توشيبا 16 قدم نوفروست GR-RT500", 19500), now)
    db.record(_prod("btech", "b1", "Toshiba Refrigerator 16 ft GR-RT500", 20500), now)
    db.record(_prod("btech", "b2", "غسالة توشيبا 8 كيلو", 15000), now)
    rows = db.search("ثلاجه توشيبا")
    assert [r["store"] for r in rows] == ["jumia", "btech"]              # Arabic finds the English one too, cheapest first
    assert db.search("toshiba gr-rt500")[0]["last_price"] == 19500
    st = db.price_stats([r["key"] for r in db.search("توشيبا")], 0)
    assert st["all_time_low"] == 15000 and st["points"] == 4
    # same model number on two stores -> cross-store comparison works outside phones too
    p = _prod("jumia", "1", "ثلاجة توشيبا 16 قدم نوفروست GR-RT500", 19500)
    d = analyze(db, p)
    assert d.others and d.others[0][0] == "btech" and d.vs_others > 0


def test_other_products_alert_rules():
    db = DB(":memory:")
    cfg = Config()
    cfg.channel_id = ""
    sent = []

    async def notify(chat, p, d, reason):
        sent.append((p.title, reason))
    sc = Scanner(cfg, db, {}, notify)
    db.ensure_user(1)
    now = int(time.time())
    fridge = "ثلاجة توشيبا 16 قدم GR-RT500"
    for i, price in enumerate([20000, 20000, 20000]):
        db.record(_prod("jumia", "f", fridge, price), now - (4 - i) * DAY)
    cheap = "جراب موبايل سيليكون"
    for i in range(3):
        db.record(_prod("jumia", "c", cheap, 300), now - (4 - i) * DAY)

    async def run():
        users = db.users()
        for title, sku, price in [(fridge, "f", 17000), (cheap, "c", 100)]:
            p = _prod("jumia", sku, title, price)
            db.record(p)
            await sc.handle(p, analyze(db, p), users, {}, True)
    asyncio.run(run())
    assert len(sent) == 0                                   # fridge -15% < 25%, case is too cheap
    db.con.execute("DELETE FROM prices WHERE key='jumia:f' AND price=17000")

    async def run2():
        p = _prod("jumia", "f", fridge, 14000)
        db.record(p)
        await sc.handle(p, analyze(db, p), db.users(), {}, True)
    asyncio.run(run2())
    assert len(sent) == 1 and "ثلاجات" not in sent[0][1]          # no category in the headline
    db.set_user(1, scope="mobiles")
    db.con.execute("DELETE FROM alerts")

    async def run3():
        p = _prod("jumia", "f", fridge, 13000)
        db.record(p)
        await sc.handle(p, analyze(db, p), db.users(), {}, True)
    asyncio.run(run3())
    assert len(sent) == 1                                   # this user wants phones only now


def test_keyword_watch():
    db = DB(":memory:")
    sc = Scanner(Config(), db, {}, None)
    got = []

    async def kw_notify(chat, k, rows, prev):
        got.append((k["keyword"], rows[0]["last_price"], prev))
    sc.keyword_notify = kw_notify
    db.ensure_user(5)
    db.record(_prod("jumia", "t1", "شاشة سامسونج 55 بوصة UA55DU7000", 20000))
    db.add_keyword(5, "شاشة سامسونج 55", None, None)
    asyncio.run(sc.scan_keywords())
    assert got == [] and db.keywords(5)[0]["best"] == 20000      # first look just remembers the price
    db.record(_prod("btech", "t2", "Samsung 55 inch TV UA55DU7000 شاشة سامسونج", 18500))
    asyncio.run(sc.scan_keywords())
    assert got == [("شاشة سامسونج 55", 18500, 20000)]
    asyncio.run(sc.scan_keywords())
    assert len(got) == 1                                          # nothing new
    db.add_keyword(5, "شاشة سامسونج 55", 18000, 18500)
    db.record(_prod("jumia", "t1", "شاشة سامسونج 55 بوصة UA55DU7000", 17900))
    asyncio.run(sc.scan_keywords())
    assert got[-1][1] == 17900                                    # hit the target


def test_rotation_cursor_and_budget():
    db = DB(":memory:")
    cfg = Config()
    calls = []

    class Rot(Store):
        name, label = "jumia", "Rot"
        def __init__(self):
            super().__init__(None)
        def owns(self, url):
            return False
        async def crawl(self, target, pages):
            calls.append(target)
            return []
    sc = Scanner(cfg, db, {}, None)
    rot = [(f"/c|{i}", 1) for i in range(5)]

    async def run(budget):
        return await sc._crawl_store(Rot(), [("/always", 1)], rot, budget)
    asyncio.run(run(100))
    assert calls == ["/always"] + [t for t, _ in rot]            # big budget: whole rotation once
    calls.clear()
    db.meta_set("cursor:jumia", 3)
    asyncio.run(run(1e-9))                                       # tiny budget: at least one step
    assert calls[0] == "/always" and calls[1:2] in ([], ["/c|3"])


def test_merge_two_copies():
    import tempfile
    from pricebot import sync
    with tempfile.TemporaryDirectory() as tmp:
        a, b = DB(os.path.join(tmp, "a.db")), DB(os.path.join(tmp, "b.db"))
        now = int(time.time())
        a.record(_prod("jumia", "1", "ثلاجة", 100), now - 100)
        b.record(_prod("jumia", "1", "ثلاجة", 90), now)           # newer on b
        b.record(_prod("btech", "2", "غسالة", 50), now)
        a.ensure_user(1); b.ensure_user(1)
        b.set_user(1, min_drop=35)                                 # changed on b
        a.add_keyword(1, "شاشة", None, None)
        b.add_keyword(1, "شاشة", None, None)
        time.sleep(1.1)
        b.remove_keyword(1, "شاشة")                               # deleted on b
        b.con.commit()
        b.con.close()
        sync.merge_into(a, os.path.join(tmp, "b.db"))
        assert a.product("jumia:1")["last_price"] == 90
        assert a.product("btech:2") is not None
        assert len(a.history("jumia:1", 0)) == 2
        assert a.user(1)["min_drop"] == 35
        assert a.keywords(1) == []
        sync.merge_into(a, os.path.join(tmp, "b.db"))             # merging twice changes nothing
        assert len(a.history("jumia:1", 0)) == 2
        a.con.close()


def test_model_key_variants():
    from pricebot.catalog import normalize_brand
    from pricebot.verify import model_key
    same = [("سامسونج جالاكسي A17  - 8 جيجابايت / 256 جيجابايت / أزرق فاتح", "Samsung Galaxy A17 8GB RAM 256GB", "samsung|a17|256"),
            ("ابل ايفون 18 برو ماكس  - 512GB / Black", "Apple iPhone 18 Pro Max 512GB", "apple|iphone18promax|512"),
            ("شاومي بوكو C95 برو - 6GB / 128GB / Black", "Xiaomi Poco C95 Pro 6/128 Black", "xiaomi|c95pro|128"),
            ("ريدمي 17 5G  - 6 جيجا بايت / 256 جيجا بايت", "Xiaomi Redmi 17 5G 6GB 256GB", "xiaomi|redmi175g|256"),
            ("سامسونج جالاكسي S26 FE - 5G - 8 جيجا بايت / 256 جيجا بايت", "Samsung Galaxy S26 FE 5G 256GB", "samsung|s26fe|256"),
            ("شاومي ريدمي نوت 17 برو بلس 5G 512 جيجا", "Xiaomi Redmi Note 17 Pro+ 5G 512GB", "xiaomi|redminote17proplus5g|512"),
            ("انفنكس هوت 60 برو 256 جيجا", "Infinix Hot 60 Pro 256GB", "infinix|hot60pro|256"),
            ("Samsung Galaxy S26 Ultra 1TB", "سامسونج جالاكسي S26 الترا 1 تيرا", "samsung|s26ultra|1024")]
    for a, b, key in same:
        assert model_key(normalize_brand(None, a), a) == key == model_key(normalize_brand(None, b), b), (a, b)
    assert model_key("samsung", "Samsung Galaxy S26 256GB") == "samsung|s26|256"   # not the FE / Ultra
    assert model_key("samsung", "Galaxy A17 5G 256GB") != model_key("samsung", "Galaxy A17 4G 256GB")
    assert model_key("honor", "HONOR 600 5G 12+256 مع سماعات x7e") == "honor|honor6005g|256"


def test_shared_copy_is_encrypted():
    from pricebot import sync
    os.environ["SYNC_KEY"] = "secret-a"
    blob = sync._seal("SQLite format 3 ثلاجة".encode())
    assert b"SQLite" not in blob and sync._open(blob).decode().endswith("ثلاجة")
    os.environ["SYNC_KEY"] = "secret-b"
    try:
        sync._open(blob)
        assert False, "opened with the wrong key"
    except Exception as e:
        assert not isinstance(e, AssertionError)
    del os.environ["SYNC_KEY"]


def test_wording_for_any_product_and_listing_peers():
    import json
    db = DB(":memory:")
    p = _prod("noon", "st1", "Sokany 6000W Steam Garment Iron SK-11063", 6666, category="garment care")
    db.record(p)
    db.con.execute("UPDATE products SET peers=? WHERE key=?", (json.dumps([["Amazon EG", 9900]]), p.key))
    d = analyze(db, p)
    text = deal_text(p, d)
    assert "✅ أرخص من Amazon.eg (9,900 ج.م) بـ <b>3,234 ج.م</b>" in text            # what you save, in pounds
    assert "الموبايل" not in text and "الضريبة" not in text                            # tax: phones only
    assert "Amazon.eg" in text and "Amazon EG" not in text      # one name per store
    assert d.others_from_listing
    sc = Scanner(Config(), db, {}, None)
    assert sc.reason_other(p, d, 20) is None                     # a comparison site's grouping is not enough
    phone = _prod("jumia", "ph", "Samsung Galaxy A17 256GB", 16000, category="mobiles")
    db.record(phone)
    d = analyze(db, phone)
    assert "الضريبة" not in deal_text(phone, d) and "الضريبة" not in deal_text(phone, dataclasses.replace(d, tax="paid"))
    assert "🧾 الضريبة مش مدفوعة" in deal_text(phone, dataclasses.replace(d, tax="unpaid"))   # the store says so itself


def test_generic_keys_ignore_specs():
    from pricebot.verify import generic_key, product_key
    assert generic_key("tp-link", "TP-Link Archer C80 AC1900 Router") is None          # AC1900 is a speed class
    assert generic_key("dell", "DELL شاشة 24 بوصة - P2425H") == "dell|p2425h"
    assert product_key("lenovo", "Lenovo LOQ 15IRX9 i7-13650HX RTX4060", "لابتوب وكمبيوتر") is None
    assert product_key("hp", "HP Victus 15-fb2063dx Ryzen 5", "لابتوب وكمبيوتر") == "hp|15fb2063dx"


def test_alsheikh_feed_tax_used_and_storage():
    import json
    from pricebot.stores.alsheikh import AlSheikh
    from pricebot.verify import product_key
    feed = {"products": [
        {"title": "ايفون 18 برو ماكس - بضمان محلي Apple", "handle": "ip18pm", "product_type": "الهواتف المحمولة",
         "options": [{"name": "الضريبة الجمركية"}, {"name": "المساحة"}],
         "variants": [{"id": 1, "option1": "غير مدفوع", "option2": "256G", "price": "76500.00", "compare_at_price": "93500",
                       "available": True},
                      {"id": 2, "option1": "مدفوع", "option2": "256G", "price": "115000.00", "available": True}]},
        {"title": "سامسونج S26 FE 5G - ضمان محلي", "handle": "s26fe", "product_type": "الهواتف المحمولة",
         "options": [{"name": "التخزين/الرام"}],
         "variants": [{"id": 3, "option1": "256/8", "price": "39000.00", "available": True}]},
        {"title": "ايفون 13 - مستعمل كسر زيرو", "handle": "ip13u", "product_type": "هواتف محمولة مستعملة",
         "options": [], "variants": [{"id": 4, "price": "20000", "available": True}]},
        {"title": "ايفون 14 برو ماكس - مجدد", "handle": "ip14r", "product_type": "الهواتف المحمولة",
         "options": [], "variants": [{"id": 5, "price": "42000", "available": True}]},
    ]}
    items = {p.sku: p for p in AlSheikh(None, "x").parse_feed(json.dumps(feed))}
    assert set(items) == {"1", "2", "3"}                           # used and refurbished left out
    assert all(p.category == "mobiles" for p in items.values())
    untaxed, taxed = items["1"], items["2"]
    assert "غير مدفوع الضريبة" in untaxed.title and "مدفوع الضريبة" in taxed.title
    k1, k2 = (product_key("apple", p.title, "mobiles") for p in (untaxed, taxed))
    assert k1 == "apple|iphone18promax|256|unpaid" and k2 == "apple|iphone18promax|256"   # never compared
    assert product_key("samsung", items["3"].title, "mobiles") == "samsung|s26fe|256"
    db = DB(":memory:")
    db.record(untaxed)
    db.record(_prod("jumia", "j", "Apple iPhone 18 Pro Max 256GB", 110000, category="mobiles"))
    d = analyze(db, untaxed)
    assert not d.others and d.tax == "unpaid"                      # no fake "34% cheaper"


def test_arabic_section_words_are_whole_words():
    from pricebot.catalog import section_for
    assert section_for("موقد غاز 4 شعلات من الفولاذ المقاوم للصدأ") != "سوبرماركت ومنظفات"   # فول
    assert section_for("بطارية إنرجايزر 9 فولت") != "سوبرماركت ومنظفات"
    assert section_for("ورق جدران ذاتي اللصق بنمط الطوب") != "سوبرماركت ومنظفات"                # بن
    assert section_for("أرزوم أوكا ماكينة إسبريسو سولو") == "أجهزة مطبخ صغيرة"                   # أرز
    assert section_for("ابل ماك بوك اير M5 - مقاس 13 بوصة") == "لابتوب وكمبيوتر"
    assert section_for("هواوي ميت باد SE - مقاس 11 بوصة") == "تابلت"
    for t in ("زيت عباد الشمس كريستال 800 مل", "مناديل فاين 10 علب", "والزيوت", "بالأرز البسمتي"):
        assert section_for(t) == "سوبرماركت ومنظفات", t


def test_handoff_knows_when_the_cloud_answers_telegram():
    from pricebot.handoff import run_is_answering
    def job(status, check=None, poll=None, quiet=None):
        steps = []
        if check: steps.append({"name": "Is the laptop running the bot?", "status": check[0], "conclusion": check[1]})
        if poll: steps.append({"name": "Run the bot once", "status": poll[0], "conclusion": poll[1]})
        if quiet: steps.append({"name": "Crawl only (the laptop answers Telegram)", "status": quiet[0], "conclusion": quiet[1]})
        return [{"status": status, "steps": steps}]
    done, todo = ("completed", "success"), ("pending", None)
    assert run_is_answering([])                                                   # run created, no job yet
    assert run_is_answering(job("queued"))                                        # waiting for a runner
    from pricebot import handoff
    handoff.BEAT_OK_AT = time.time()          # GitHub has the laptop's fresh heartbeat: a queued run will stand by
    try:
        assert not run_is_answering([]) and not run_is_answering(job("queued"))
        assert run_is_answering(job("in_progress", ("in_progress", None), todo))  # a started one still decides
    finally:
        handoff.BEAT_OK_AT = 0.0
    assert run_is_answering(job("in_progress", ("in_progress", None), todo))      # deciding
    assert run_is_answering(job("in_progress", done, ("in_progress", None)))      # answering now
    assert run_is_answering(job("in_progress", done, todo))                       # about to answer
    assert run_is_answering(job("in_progress", done))                             # steps not listed yet
    assert not run_is_answering(job("in_progress", done, ("completed", "skipped"),
                                    ("completed", "skipped")))                    # laptop on: skipped run
    assert not run_is_answering(job("in_progress", done, ("completed", "skipped"),
                                    ("in_progress", None)))                       # forced test: crawl only
    assert not run_is_answering(job("in_progress", done, done))                   # finished answering, saving
    standby = [{"status": "in_progress", "steps": [
        {"name": "Is the laptop running the bot?", "status": "completed", "conclusion": "success"},
        {"name": "Stand by while the laptop runs the bot", "status": "in_progress", "conclusion": None},
        {"name": "Run the bot once", "status": "pending", "conclusion": None}]}]
    assert not run_is_answering(standby)                                          # waiting to start the next run
    standby[0]["steps"][1].update(status="completed", conclusion="skipped")
    assert run_is_answering(standby)                                              # laptop was off: it will answer


def test_budget_questions_are_understood():
    from pricebot.query import parse_budget, split_section
    cases = {
        "سامسونج تحت 15000": ("سامسونج", None, 15000),
        "موبايل من 10 لـ 20 ألف": ("موبايل", 10000, 20000),
        "ثلاجة اقل من 25k": ("ثلاجة", None, 25000),
        "موبايل بين 8000 و 12000": ("موبايل", 8000, 12000),
        "تكييف 1.5 حصان تحت ٣٠ ألف": ("تكييف 1.5 حصان", None, 30000),
        "سماعة فوق 2000": ("سماعة", 2000, None),
    }
    for text, (words, low, high) in cases.items():
        b = parse_budget(text)
        assert (b.words, b.low, b.high) == (words, low, high), (text, b)
    for plain in ("A57 256", "ثلاجة 18 قدم", "redmi note 13 8/256", "S26 FE", "تحت 5"):
        assert not parse_budget(plain).any, plain
    assert split_section("موبايل سامسونج") == ("mobiles", "سامسونج")
    assert split_section("ديب فريزر") == ("ثلاجات وديب فريزر", "")
    assert split_section("مناديل") == (None, "مناديل")                       # a product, not a section
    assert split_section("ايفون 16") == ("mobiles", "apple 16")


def test_budget_search_one_line_per_model_and_no_junk():
    db = DB(":memory:")
    db.record(_prod("jumia", "1", "Samsung Galaxy A57 5G 256GB", 29000, category="mobiles"))
    db.record(_prod("btech", "2", "سامسونج جالاكسي A57 5G 256 جيجا", 30500, category="mobiles"))
    db.record(_prod("amazon", "3", "Samsung Galaxy A37 5G 256GB", 21000, category="mobiles"))
    db.record(_prod("noon", "4", "Samsung Galaxy S25 Ultra 256GB", 12999, category="mobiles"))   # wrong listing
    db.record(_prod("amazon", "5", "ميكروفون لافالير لاسلكي لأجهزة آيفون 256GB", 5800, category="mobiles"))
    section, models = db.budget_search("موبايل سامسونج", None, 35000)
    assert section == "mobiles"
    titles = [m["row"]["title"] for m in models]
    assert len(models) == 2 and "A57" in titles[0] and "A37" in titles[1], titles   # dearest model first
    assert models[0]["row"]["last_price"] == 29000 and models[0]["stores"] == {"jumia", "btech"}


def test_macs_and_accessories_are_not_phones():
    db = DB(":memory:")
    db.record(_prod("alsheikh", "m", "ابل ماك بوك اير M5 - مقاس 13 بوصة - 256GB / 16GB RAM", 60000, category="mobiles"))
    db.record(_prod("amazon", "x", "ميكروفون لافالير لاسلكي لأجهزة آيفون", 5800, category="mobiles"))
    db.record(_prod("jumia", "p", "Xiaomi Redmi Note 17 Pro 256GB + Free Buds 8 Active", 25899, category="mobiles"))
    db.record(_prod("alsheikh", "n", "ابل ماك ميني M4 - 256GB / 12GB RAM Apple", 29000))
    cats = {r["sku"]: r["category"] for r in db.con.execute("SELECT sku, category FROM products")}
    assert cats["m"] != "mobiles" and cats["x"] != "mobiles" and cats["n"] != "mobiles"
    assert cats["p"] == "mobiles"                                                    # a phone with a gift


def test_store_health_messages_once_and_on_recovery():
    import json
    from pricebot.health import StoreRun, update, report
    db = DB(":memory:")
    labels = {"jumia": "Jumia", "amazon": "Amazon.eg"}
    bad = lambda: StoreRun(tried=10, failed=10, last_error="ValueError: no products block")
    good = lambda: StoreRun(tried=10, products=400)
    assert update(db, {"jumia": good()}, labels, "laptop") == []
    assert update(db, {"jumia": bad()}, labels, "laptop") == []
    assert update(db, {"jumia": bad()}, labels, "laptop") == []
    msg = update(db, {"jumia": bad()}, labels, "laptop")
    assert len(msg) == 1 and "Jumia" in msg[0] and "no products block" in msg[0]
    assert update(db, {"jumia": bad()}, labels, "laptop") == []            # told once, not every run
    back = update(db, {"jumia": good()}, labels, "laptop")
    assert len(back) == 1 and "رجع" in back[0]
    assert update(db, {"jumia": StoreRun(tried=10, products=0, empty=10)}, labels, "laptop") == []
    # blocked: expected on GitHub's servers, worth a word after half a day at home
    for _ in range(10):
        assert update(db, {"amazon": StoreRun(blocked=True)}, labels, "cloud") == []
    db2 = DB(":memory:")
    refused = lambda who: [m for _ in range(7) for m in update(db2, {"amazon": StoreRun(blocked=True)}, labels, who)]
    assert refused("laptop") == []                                          # a pause of some hours passes by itself
    st = json.loads(db2.meta_get("health:amazon"))
    db2.meta_set("health:amazon", json.dumps({**st, "blocked_since": int(time.time()) - 13 * 3600}))
    assert refused("server") == []                                          # a server is refused as a rule
    said = refused("laptop")                                                # half a day at home
    assert len(said) == 1 and "Amazon.eg" in said[0]
    assert "Jumia" in report(db, labels) and "Amazon.eg" in report(db, labels)
    assert StoreRun().verdict == "idle"                                     # skipped this run: no verdict


def test_price_verdict_needs_days_and_reads_them_right():
    db = DB(":memory:")
    now = int(time.time())
    def day(n, price):
        db.con.execute("INSERT INTO prices(key, price, ts) VALUES('k', ?, ?)", (price, now - n * 86400))
    for n in range(3):
        day(n, 1000)
    assert db.price_verdict(["k"], 900) is None                      # 3 days: too little to judge
    for n, p in enumerate([1000, 1100, 1200, 1150, 1100, 1050, 1000, 1200, 1250, 1300], 3):
        day(n, p)
    assert db.price_verdict(["k"], 950).startswith("🟢 ده أقل سعر")
    assert db.price_verdict(["k"], 1000).startswith("🟢")
    assert db.price_verdict(["k"], 1290).startswith("🔴")
    assert db.price_verdict(["k"], 1120).startswith("🟡")


def test_price_chart_is_a_png():
    from pricebot.chart import price_chart
    now = int(time.time())
    png = price_chart({"Jumia": [(now - 86400, 45000), (now - 3600, 40444)], "B.TECH": [(now - 7200, 39490)]}, now)
    assert png and png[:8] == b"\x89PNG\r\n\x1a\n"
    assert price_chart({"Jumia": [(now, 1000)]}, now) is None          # one point: nothing to draw


def test_budget_watch_tells_when_a_model_comes_into_the_budget():
    import asyncio
    from pricebot.config import Config
    from pricebot.query import parse_budget
    from pricebot.scanner import Scanner
    db = DB(":memory:")
    now = int(time.time())
    db.record(_prod("jumia", "a57", "Samsung Galaxy A57 5G 256GB", 32000, category="mobiles"), now - 2 * 86400)
    db.record(_prod("jumia", "a57", "Samsung Galaxy A57 5G 256GB", 29500, category="mobiles"), now)
    db.record(_prod("btech", "a37", "Samsung Galaxy A37 5G 256GB", 21000, category="mobiles"), now - 2 * 86400)
    db.record(_prod("btech", "a37", "Samsung Galaxy A37 5G 256GB", 21000, category="mobiles"), now)
    db.ensure_user(1)
    db.add_keyword(1, "موبايل سامسونج تحت 30000", None, None)
    got = []
    async def notify(chat, k, budget, row, before, n):
        got.append((row["title"], row["last_price"], before))
    sc = Scanner(Config(), db, {}, None)
    sc.keyword_notify = lambda *a: None
    sc.budget_notify = notify
    k = db.keywords()[0]
    assert asyncio.run(sc._scan_budget_watch(k, parse_budget(k["keyword"]), "jumia,btech")) == 1
    assert got == [("Samsung Galaxy A57 5G 256GB", 29500, 32000)]                # the A37 was always in it
    assert asyncio.run(sc._scan_budget_watch(k, parse_budget(k["keyword"]), "jumia,btech")) == 0   # once


def test_typos_are_corrected_to_words_the_stores_use():
    db = DB(":memory:")
    for i, t in enumerate(["شاومي ريدمي 15", "شاومي ريدمي نوت 15", "شاومي بوكو", "مكواة بخار تيفال", "مكواة بخار فيليبس",
                           "مكواة بخار سوكاني", "مشاوي كهربائية", "سامسونج A57"]):
        db.record(_prod("jumia", str(i), t, 1000 + i))
    assert db.corrected("تلفزيون شاوي") == "تلفزيون شاومي"          # the brand, not "مشاوي"
    assert db.corrected("سامسنج a57") == "سامسونج a57"
    assert db.corrected("مكوه بخار") == "مكواه بخار"
    assert db.corrected("شاومي") is None                              # nothing to fix
    assert db.corrected("A57 256") is None                            # model numbers are never "fixed"


def test_galaxy_alone_does_not_make_samsung():
    from pricebot.catalog import normalize_brand
    assert normalize_brand("", "Tecno Camon 40 Pro Dual SIM Galaxy Black 12GB RAM 256GB") == "tecno"
    assert normalize_brand("ADIDAS", "ADIDAS حذاء أديداس جالاكسي 7 للجري") == "adidas"
    assert normalize_brand("", "Samsung Galaxy A57 5G") == "samsung"
    assert normalize_brand("", "جالاكسي A57 256 جيجا") == "samsung"
    assert normalize_brand("Samsung", "Galaxy Buds 3 Pro") == "samsung"


def test_sections_go_by_the_first_word_of_the_title():
    from pricebot.catalog import section_for as s
    assert s("Beko فرن غاز مع شواية مدمجة، 2 مروحة، مقاس 90 سم", "") == "بوتاجازات وأفران"
    assert s("Fabyo جاكيت شتوي للبنات - وردي", "") == "ملابس وأحذية"            # "للبنات" is not coffee
    assert s("شاشة ديل P Series ، مقاس 23.8 بوصة", "") == "لابتوب وكمبيوتر"
    assert s("مروحة ستاند ATA مقاس 18 بوصة", "") == "تكييفات ومراوح"
    assert s("MSI Cyborg 15 Gaming Laptop", "") == "لابتوب وكمبيوتر"
    assert s("لعبة Ghost of Yotei PS5 - بلاي ستيشن 5", "") == "ألعاب وبلايستيشن"
    assert s("سيارة سباق ريموت كنترول للأطفال لعبة", "") == "رياضة وألعاب أطفال"
    assert s("Beko ماكينة تحضير قهوة إسبريسو", "") == "أجهزة مطبخ صغيرة"
    assert s("Illy قهوة اسبريسو مطحونة", "") == "سوبرماركت ومنظفات"


def test_samsung_a26_5g_is_the_a26():
    from pricebot.verify import product_key as k
    assert k("samsung", "Samsung جالكسي A26 5G 128 جيجابايت", "mobiles") == "samsung|a26|128"
    assert k("samsung", "Samsung Galaxy A16 5G 128GB", "mobiles") == "samsung|a165g|128"   # A16 has a 4G too
    assert k("samsung", "Samsung Galaxy A16 4G 128GB", "mobiles") == "samsung|a16|128"


def test_back_in_stock_alert_once():
    import asyncio
    from pricebot.stores.base import Product
    db = DB(":memory:")
    db.ensure_user(1)
    state = {"in_stock": False}

    class Fake:
        name, label, blocked = "dream2000", "Dream 2000", False
        def owns(self, url): return "dream" in url
        async def fetch(self, url):
            return Product(store="dream2000", sku="9", title="Samsung Galaxy A26 5G 128GB", price=15990,
                           url=url, category="mobiles", in_stock=state["in_stock"])

    sent = []
    async def notify(chat, p, d, reason): sent.append((chat, reason))
    sc = Scanner(Config(), db, {"dream2000": Fake()}, notify)
    p, d = asyncio.run(sc.check_product("https://dream/a26"))
    assert p is not None and d is None and not p.in_stock
    assert db.history(p.key, 0) == [] and db.search("A26") == []     # no price, not a current offer
    db.add_watch(1, p.key, None)
    db.meta_set(f"oos:{p.key}", "1")
    asyncio.run(sc.scan_watches())
    assert sent == []                                                  # still sold out
    state["in_stock"] = True
    asyncio.run(sc.scan_watches())
    assert len(sent) == 1 and "رجع متاح" in sent[0][1]
    asyncio.run(sc.scan_watches())
    assert len(sent) == 1                                              # once


def test_dream_promo_code_from_product_page():
    from pricebot.stores.dream2000 import parse_promo
    page = ('<div class="dm-promo-main"><span>5%</span> OFF</div><div>Get 5% off when you use discount code</div>'
            '<small>Discount valid for cash, Visa, Master Card and valU only</small>'
            '<div class="dm-promo-code">SAVE5</div><button>Copy</button>')
    codes = parse_promo(page, "dream2000")
    assert [c["code"] for c in codes] == ["SAVE5"] and "5%" in codes[0]["details"] and "فاليو" in codes[0]["details"]
    assert parse_promo("<p>no promo here</p>", "dream2000") == []


def test_weekly_report_only_real_drops():
    from pricebot.messages import weekly_text
    db = DB(":memory:")
    now = int(time.time())
    H = 3600
    # a real drop: 20,000 for two days, now 17,000, other stores 17,500
    for ts, pr in ((now - 60 * H, 20000), (now - 30 * H, 20000), (now - H, 17000)):
        db.record(_prod("jumia", "a57", "Samsung Galaxy A57 5G 256GB", pr, category="mobiles"), ts)
    db.record(_prod("btech", "a57", "Samsung Galaxy A57 5G 256GB", 17500, category="mobiles"), now - H)
    # an inflated "was": 30,000 while others sell it at 15,000
    for ts, pr in ((now - 60 * H, 30000), (now - 30 * H, 30000), (now - H, 18155)):
        db.record(_prod("jumia", "x7d", "Honor X7d 5G 256GB", pr, category="mobiles"), ts)
    db.record(_prod("amazon", "x7d", "Honor X7d 256GB", 15000, category="mobiles"), now - H)
    ch = db.weekly_changes(7)
    titles = [r["title"] for _, r, _ in ch["drops"]]
    assert titles == ["Samsung Galaxy A57 5G 256GB"]
    text = weekly_text(ch, phones_only=True)
    assert "17,000" in text and "Honor" not in text and "مين كان الأرخص" in text


def test_compare_picks_the_plain_model_unless_asked():
    import asyncio, types
    from pricebot.bot import PriceBot
    b = PriceBot.__new__(PriceBot)
    b.db = DB(":memory:")
    for sku, t, pr in (("1", "Apple iPhone 17 256GB", 60000), ("2", "Apple iPhone 17 Pro Max 256GB", 90000),
                       ("3", "Apple iPhone 17 Pro Max 256GB", 91000)):
        b.db.record(_prod("jumia" if sku != "3" else "btech", sku, t, pr, category="mobiles"))
    plain = b._compare_side("ايفون 17", ["jumia", "btech"])
    assert plain["row"]["title"] == "Apple iPhone 17 256GB"
    pm = b._compare_side("ايفون 17 برو ماكس", ["jumia", "btech"])
    assert "Pro Max" in pm["row"]["title"] and pm["stores"] == 2


def test_search_feet_and_glued_model_numbers():
    db = DB(":memory:")
    db.record(_prod("btech", "f1", "ثلاجة بيكو ديفروست 438 لتر، سيلفر", 17300))
    db.record(_prod("btech", "f2", "ثلاجة بيكو ديفروست 300 لتر", 12000))
    db.record(_prod("jumia", "z8", "Samsung Galaxy Z Fold8 256GB", 90000, category="mobiles"))
    db.record(_prod("jumia", "p1", "Apple iPhone 17 Pro Max 256GB", 90000, category="mobiles"))
    assert [r["title"][:20] for r in db.search("ثلاجة 18 قدم")] == ["ثلاجة بيكو ديفروست 4"]
    assert len(db.search("فولد 8")) == 1
    assert len(db.search("ايفون 17 برو ماكس")) == 1


def test_new_phone_launch_needs_two_stores_and_a_mature_database():
    db = DB(":memory:")
    now = int(time.time())
    db.record(_prod("jumia", "old", "Samsung Galaxy A16 128GB", 7000, category="mobiles"), now - 30 * DAY)
    db.record(_prod("jumia", "old", "Samsung Galaxy A16 128GB", 7000, category="mobiles"), now)
    db.record(_prod("jumia", "n1", "Samsung Galaxy S27 256GB", 50000, category="mobiles"), now - DAY)
    db.record(_prod("btech", "n2", "Samsung Galaxy S27 5G 512GB", 49000, category="mobiles"), now - DAY)
    db.record(_prod("jumia", "one", "Xiaomi Redmi 20 128GB", 8000, category="mobiles"), now - DAY)
    db.record(_prod("jumia", "case", "Samsung Galaxy S27 Case cover", 3000, category="mobiles"), now)
    got = db.new_models()
    assert [m["base"] for m in got] == ["samsung|s27"], got
    assert got[0]["row"]["last_price"] == 49000 and got[0]["stores"] == ["btech", "jumia"]
    young = DB(":memory:")
    young.record(_prod("jumia", "n1", "Samsung Galaxy S27 256GB", 50000, category="mobiles"))
    young.record(_prod("btech", "n2", "Samsung Galaxy S27 256GB", 49000, category="mobiles"))
    assert young.new_models() == []
    sc = Scanner.__new__(Scanner)
    sc.db = db
    assert len(sc.fresh_launches()) == 1 and sc.fresh_launches() == []


def test_gone_pages_are_skipped_for_a_while():
    import httpx
    from pricebot.config import Config

    class Gone(Store):
        name, label = "jumia", "Jumia"
        calls = []

        async def crawl(self, target, pages):
            self.calls.append(target)
            if target == "/dead/":
                req = httpx.Request("GET", "https://x.test/dead/")
                raise httpx.HTTPStatusError("404", request=req, response=httpx.Response(404, request=req))
            return [_prod("jumia", target, "Samsung Galaxy A16 128GB", 7000, category="mobiles")]

    db = DB(":memory:")
    st = Gone(None)
    sc = Scanner.__new__(Scanner)
    sc.db, sc.store_runs = db, {}
    asyncio.run(sc._crawl_store(st, [("/dead/", 1), ("/ok/", 1)]))
    asyncio.run(sc._crawl_store(st, [("/dead/", 1), ("/ok/", 1)]))
    assert st.calls == ["/dead/", "/ok/", "/ok/"], st.calls
    assert sc.store_runs["jumia"].failed == 0


def test_short_title_drops_filler():
    from pricebot.catalog import short_title
    assert short_title("Apple iPhone 17 256GB 5G (Nano SIM + eSIM) With FaceTime Sage") == "Apple iPhone 17 256GB 5G Sage"
    assert short_title("ايفون 18 برو - يدعم فيس تايم - بضمان محلي Apple - غير مدفوع الضريبة") == "ايفون 18 برو - غير مدفوع الضريبة"
    long = short_title("Samsung Galaxy S26 Ultra 512GB Titanium Black with a very long description here", 40)
    assert long.endswith("…") and len(long) <= 41 and not long[:-1].endswith(" ")


def test_bigger_storage_tip_and_arabic_c_suffix():
    from pricebot.verify import model_key
    assert model_key("xiaomi", "شاومي ريدمي 15 سي 256GB") == "xiaomi|redmi15c|256"
    db = DB(":memory:")
    for st, sku, t, pr in (("jumia", "1", "Samsung Galaxy A57 128GB", 20000), ("btech", "2", "Samsung Galaxy A57 256GB", 21000),
                           ("jumia", "3", "Samsung Galaxy A57 512GB", 30000), ("jumia", "4", "Samsung Galaxy A57 Pro 256GB", 20500)):
        db.record(_prod(st, sku, t, pr, category="mobiles"))
    row = db.product("jumia:1") or db.con.execute("SELECT * FROM products WHERE sku='1'").fetchone()
    tip = db.storage_tip(row)
    assert tip and tip["size"] == 256 and tip["extra"] == 1000 and tip["row"]["store"] == "btech"
    assert db.storage_tip(row, ["jumia"]) is None          # only the 512 there, and that's 50% more


def test_flat_history_is_compacted_but_deals_and_verdicts_still_work():
    from pricebot.db import compact_history
    from pricebot.sync import shrink_for_sharing
    db = DB(":memory:")
    now = int(time.time())
    for d in range(40, 0, -1):                      # 40 days at 1000, daily points
        db.record(_prod("btech", "k1", "غسالة توشيبا 8 كيلو", 1000), now - d * DAY)
    before = db.con.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
    compact_history(db.con)
    after = db.con.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
    assert before >= 40 and after <= 6, (before, after)
    key = db.con.execute("SELECT key FROM products").fetchone()[0]
    assert len(db.daily_lows([key], 60)) >= 40           # the flat stretch still counts day by day
    p = _prod("btech", "k1", "غسالة توشيبا 8 كيلو", 700)
    db.record(p)
    d = analyze(db, p)
    assert d.has_history and d.is_deal(20)                 # a 30% drop is still a deal after compaction
    assert "أقل سعر" in db.price_verdict([key], 700)
    for i in range(5):
        db.record(_prod("jumia", f"x{i}", f"كوباية {i}", 50 + i))
    assert shrink_for_sharing(db.con, max_products=3) == 3
    assert db.con.execute("SELECT COUNT(*) FROM products WHERE sku='k1'").fetchone()[0] == 1


def test_mobilaty_listing_and_product_page():
    from pricebot.stores.mobilaty import Mobilaty
    item = """<div class="wd-product product instock" data-id="1"><h3 class="wd-entities-title">
      <a href="https://mobilaty.com/ar/product/a57/?x=1">Samsung Galaxy A57 – 256 GB, 8 GB, اسود</a></h3>
      <span class="price"><del><span class="woocommerce-Price-amount amount">38,000EGP</span></del>
      <ins><span class="woocommerce-Price-amount amount">31,500EGP</span></ins></span>
      <div class="wd-product-detail wd-product-sku">رمز المنتج 8806099</div></div>"""
    gone = item.replace("instock", "outofstock").replace('data-id="1"', 'data-id="2"').replace("8806099", "1")
    m = Mobilaty(None, "x")
    got = m.parse_listing(item + gone, phones=True)
    assert len(got) == 1 and got[0].price == 31500 and got[0].list_price == 38000
    assert got[0].sku == "8806099" and got[0].url.endswith("/a57/") and got[0].category == "mobiles"
    assert len(m.parse_listing(item + gone, sold_out_too=True)) == 2
    page = """<script type="application/ld+json">{"@graph":[{"@type":"Product","name":"Apple iPhone 15 128GB","sku":"19",
      "offers":[{"price":"63300","availability":"https://schema.org/InStock","priceSpecification":[
      {"price":"76000","priceType":"https://schema.org/ListPrice"}]}]}]}</script>"""
    p = m.parse_product(page, "https://mobilaty.com/ar/product/iphone-15/")
    assert p.price == 63300 and p.list_price == 76000 and p.in_stock and p.category == "mobiles"


def test_each_store_is_saved_as_soon_as_it_finishes():
    class Fast(Store):
        name, label = "btech", "B.TECH"

        async def crawl(self, target, pages):
            return [_prod("btech", "a", "Samsung Galaxy A16 128GB", 7000, category="mobiles"),
                    _prod("btech", "a", "Samsung Galaxy A16 128GB", 7000, category="mobiles")]

    db = DB(":memory:")
    sc = Scanner.__new__(Scanner)
    sc.db, sc.store_runs, sc.stores = db, {}, {}
    sc.code_info = lambda store, text: (None, None)
    seen = set()
    kept = asyncio.run(sc._crawl_and_save(Fast(None), [("/x/", 1)], [], 0, seen))
    assert len(kept) == 1 and db.con.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 1


def test_twob_listing_learns_more_pages():
    from pricebot.stores.twob import TwoB, SECTIONS
    item = """<li class="product-item"><a class="product-item-link" href="https://2b.com.eg/ar/a37.html">
      حجز مسبق سامسونج جلاكسى A37 5G - رامات 12 جيجا - 256 جيجا بايت</a>
      <span data-product-id="49"></span><span data-price-type="finalPrice" data-price-amount="31999"></span>
      <span data-price-type="oldPrice" data-price-amount="45199"></span></li>"""
    t = TwoB(None, "x")
    got = t.parse_listing(item, phones=True)
    assert len(got) == 1 and got[0].price == 31999 and got[0].list_price == 45199 and got[0].sku == "49"
    assert got[0].title.startswith("سامسونج") and got[0].category == "mobiles"
    db = DB(":memory:")
    db.record(got[0])
    assert db.con.execute("SELECT model_key FROM products").fetchone()[0] == "samsung|a37|256"

    async def fake_get(url):
        return item + ('<li class="item pages-item-next"></li>' if "p=3" in url else "")
    t._get = fake_get
    asyncio.run(t.crawl(SECTIONS[0] + "?p=3", 1))
    assert t._last[SECTIONS[0]] == 8
    asyncio.run(t.crawl(SECTIONS[0] + "?p=8", 1))
    assert t._last[SECTIONS[0]] == 8 and len(asyncio.run(t.plan())) >= 8


def test_night_alerts_wait_for_the_morning():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from pricebot.bot import PriceBot
    sent = []

    class FakeTg:
        async def send_message(self, chat, text, **kw):
            sent.append((chat, text))

        async def send_photo(self, chat, photo, **kw):
            sent.append((chat, kw.get("caption")))

    b = PriceBot.__new__(PriceBot)
    b.db = DB(":memory:")
    b.app = type("A", (), {"bot": FakeTg()})()
    b.stores = {"btech": Store(None)}
    b.db.ensure_user(5)
    p = _prod("btech", "w1", "غسالة توشيبا 8 كيلو", 9000)
    b.db.record(p)
    d = analyze(b.db, p)
    PriceBot.is_night = staticmethod(lambda now=None: True)
    try:
        asyncio.run(b.send_deal(5, p, d, "📉 نزول حقيقي"))
        assert sent == [] and b.db.con.execute("SELECT COUNT(*) FROM held").fetchone()[0] == 1
        b.db.set_user(5, night=0)
        asyncio.run(b.send_deal(5, p, d, "📉 نزول حقيقي"))
        assert len(sent) == 1                       # night mode off: straight away
    finally:
        PriceBot.is_night = staticmethod(lambda now=None: (now or datetime.now(ZoneInfo("Africa/Cairo"))).hour < 8)
    sent.clear()
    b.db.record(_prod("btech", "w1", "غسالة توشيبا 8 كيلو", 9900))   # went back up by morning
    assert asyncio.run(b.morning_digest()) == 1
    assert "صباح الخير" in sent[0][1] and "رجع غلي" in sent[0][1]
    assert b.db.con.execute("SELECT COUNT(*) FROM held").fetchone()[0] == 0


def test_a_paused_store_stays_paused_after_a_restart():
    from pricebot.config import Config

    class Shy(Store):
        name, label = "dream2000", "Dream 2000"
        calls = 0

        async def crawl(self, target, pages):
            Shy.calls += 1
            self.blocked_until = time.time() + 3600
            from pricebot.stores import StoreBlocked
            raise StoreBlocked("Dream 2000")

    db = DB(":memory:")
    cfg = Config.__new__(Config)
    cfg.plan = {"dream2000": {"always": [("/a/", 1)], "rotate": []}}
    cfg.store_budget, cfg.favorite_brands = 10, set()
    sc = Scanner(cfg, db, {"dream2000": Shy(None)}, None)
    sc.refresh_codes = lambda: asyncio.sleep(0, result=[])
    sc.scan_keywords = lambda sent_to=None: asyncio.sleep(0, result=0)
    asyncio.run(sc.crawl_all())
    assert float(db.meta_get("blocked:dream2000")) > time.time()
    sc2 = Scanner(cfg, db, {"dream2000": Shy(None)}, None)     # "restart": a fresh store object
    sc2.refresh_codes = sc.refresh_codes
    sc2.scan_keywords = sc.scan_keywords
    asyncio.run(sc2.crawl_all())
    assert Shy.calls == 1


def test_interest_free_installments():
    from pricebot import installments as I
    from pricebot.messages import price_text
    assert I.months_for(14933, 179199) == 12 and I.months_for(15500, 179199) is None
    assert I.months_for(4249, 50999) == 12 and I.months_for(4260, 50999) is None    # +0.25% is not 0%   # 15,500 x 12 has interest
    page = """<script type="application/json" data-bnpl-data>{"fintech":[{"name":"Forsa","plans":[
      {"months":12,"deposit":null,"fees":"0%","interest":"0%","monthly":"4417"},
      {"months":24,"deposit":"0%","fees":"0%","interest":null,"monthly":"2900"}]},
      {"name":"valu","plans":[{"months":6,"deposit":"0%","fees":"5%","interest":"0%","monthly":"8833"}]}]}</script>"""
    assert I.twob_plans(page, 52999) == [("فرصة", 12)]          # 24 months costs more, valU has a 5% fee
    assert I.best([("فرصة", 12), ("CIB", 12), ("فرصة", 6)]) == ("فرصة، CIB", 12, (6, 12), (("CIB", 12), ("فرصة", 12)))
    vf = I.best([("بنك مصر", 18), ("CIB", 18), ("الإمارات دبي الوطني", 24), ("CIB", 6)])
    assert vf[:3] == ("الإمارات دبي الوطني", 24, (6, 18, 24)) and dict(vf[3])["CIB"] == 18
    assert I.decode(I.encode(vf)) == vf
    assert "حسب البنك أو الشركة: الإمارات دبي الوطني 24 · CIB 18 · بنك مصر 18" in I.line(vf, 51000)
    assert I.mobilaty_plan("تقسيط بنك مصر (0% رسوم شراء، 0% فوائد) — 6 شهور, تقسيط بنك مصر (0% رسوم شراء، 0% فوائد) — 12 شهر") == ("بنك مصر", 12, (6, 12), ())
    assert I.decode(I.encode(("أورنج", 24, (6, 12, 18, 24)))) == ("أورنج", 24, (6, 12, 18, 24), ())
    assert I.decode("بنك مصر|12") == ("بنك مصر", 12, (12,), ())            # plans saved before the lengths list
    full = I.line(("أورنج", 24, (6, 12, 15, 18, 24)), 48000, where="Orange")
    assert "لحد <b>24 شهر</b> في Orange" in full and "6 شهور = 8,000" in full and "15 شهر" not in full
    assert I.line(("فودافون", 12), 51000, short=True) == "💳 لحد 12 شهر بدون فوايد (4,250/شهر)"
    db = DB(":memory:")
    p = _prod("mobilaty", "m1", "Samsung Galaxy A57 256GB", 30000, category="mobiles")
    p.installment = I.encode(("بنك مصر", 12, (6, 12)))
    db.record(p)
    db.record(_prod("twob", "t1", "Samsung Galaxy A57 256GB", 29000, category="mobiles"))
    db.record(_prod("jumia", "j1", "Samsung Galaxy A57 256GB", 28000, category="mobiles"))
    db.set_store_installment("twob", ("فرصة", 6))
    rows = db.search("A57")
    plans = {r["store"]: db.installment(r) for r in rows}
    assert plans == {"jumia": None, "twob": ("فرصة", 6, (6,), ()), "mobilaty": ("بنك مصر", 12, (6, 12), ())}
    text = price_text("A57", rows, {}, {}, plan_of=db.installment)
    # the cheapest total you can pay without interest first (2B 29,000 over 6 months), not the longest plan
    assert "💳 أرخص تقسيط بدون فوايد: <b>29,000 ج.م</b> في" in text and ">2B</a> ← <b>4,833 ج.م</b> في الشهر × 6 شهر (فرصة)" in text
    # the lower monthly payment on a dearer price is one short line, with what it costs more
    assert "أو قسط أقل: 2,500 ج.م × 12 شهر في" in text and ">Mobilaty</a>، بس الإجمالي أغلى بـ 1,000 ج.م" in text
    assert len(text.split("\n")) <= 13


def test_vodafone_phones_first():
    from pricebot.stores.vodafone import Vodafone, is_phone_page
    assert is_phone_page("/ar/prod/samsung-galaxy-s26-fe-5g-512gb")
    assert not is_phone_page("/ar/prod/samsung-galaxy-watch-8") and not is_phone_page("/ar/prod/bosch-dishwasher")
    v = Vodafone(None, "x")
    v._pages = sorted([f"/ar/prod/samsung-galaxy-a{i}" for i in range(50)] + ["/ar/prod/bosch-dishwasher"])
    assert len(v.priority()) == 50                 # first run: every phone
    seen = []
    for _ in range(2):
        seen += [p for p, _ in v.priority()]
    assert len(seen) == 50 + 20 and set(seen) == {p for p in v._pages if "galaxy" in p}   # all phones within 2 runs


def test_model_search_is_exact():
    db = DB(":memory:")
    for sku, title, price in [("1", "Samsung Galaxy S26 256GB", 52000), ("2", "Samsung Galaxy S26 FE 256GB", 39000),
                              ("3", "Samsung Galaxy S26 Ultra 512GB", 80000), ("4", "Samsung Galaxy S26+ 256GB", 60000),
                              ("5", "Xiaomi Redmi Note 17 Pro 5G 256GB", 20000), ("6", "Xiaomi Redmi Note 17 Pro Max 5G 256GB", 25000)]:
        db.record(_prod("noon", sku, title, price, category="mobiles"))
    assert [r["sku"] for r in db.search("s26")] == ["1"]                     # not the FE, Plus or Ultra
    assert [r["sku"] for r in db.search("S26 FE")] == ["2"]
    assert [r["sku"] for r in db.search("s26 ultra")] == ["3"]
    assert [r["sku"] for r in db.search("نوت 17 برو")] == ["5"]              # "Redmi ... 5G" still counts


def test_orange_store():
    from pricebot.stores.orange import Orange
    o = Orange(None, "x")
    listing = [{"Id": 1, "Name": "Samsung Galaxy S26 FE", "SEName": "samsung-galaxy-s26-fe", "IsAvailableForAddToCart": True,
                "CashPrice": {"Price": {"Amount": 38999.0}, "OldPrice": {"Amount": 45950.0}},
                "InstallmentPrice": {"Price": 3250, "Month": 12}, "Breadcrumb": [{"SeName": "smart-phones"}]},
               {"Id": 2, "Name": "Anker Cable", "SEName": "anker-cable", "CashPrice": {"Price": {"Amount": 249.0}},
                "InstallmentPrice": {"Price": 30, "Month": 12}, "Breadcrumb": [{"SeName": "accessories"}]}]
    a, b = o.parse_listing(listing)
    assert a.category == "mobiles" and a.list_price == 45950 and a.installment == "أورنج|12"
    assert o.parse_listing(listing, {6, 12, 24})[0].installment == "أورنج|12|6,12"  # lengths up to the product's own
    assert a.url == "https://eshop.orange.eg/ar/smart-phones/p/samsung-galaxy-s26-fe"     # the bare /ar/<name> is refused
    assert b.installment is None                                          # 30 x 12 = 360, not 249: it has interest
    detail = {"Id": 1, "Name": "Samsung Galaxy S26 FE", "SeName": "samsung-galaxy-s26-fe",
              "Attributes": [{"Name": "Storage", "Values": [{"Id": 10, "Name": "8/256 GB"}, {"Id": 11, "Name": "8/512 GB"}]},
                             {"Name": "Colors", "Values": [{"Id": 20, "Name": "Black"}, {"Id": 21, "Name": "Blue"}]}],
              "Combinations": [
                  {"AttributeValues": [{"AttributeValueId": 10}, {"AttributeValueId": 20}], "Price": {"Amount": 38999.0}, "IsAvailable": False},
                  {"AttributeValues": [{"AttributeValueId": 10}, {"AttributeValueId": 21}], "Price": {"Amount": 38999.0}, "IsAvailable": True},
                  {"AttributeValues": [{"AttributeValueId": 11}, {"AttributeValueId": 20}], "Price": {"Amount": 50999.0}, "IsAvailable": True}]}
    found = {p.title: (p.price, p.in_stock) for p in o.parse_details(detail, ("أورنج", 12))}
    assert found == {"Samsung Galaxy S26 FE 8/256 GB": (38999, True), "Samsung Galaxy S26 FE 8/512 GB": (50999, True)}


def test_vodafone_checked_plans():
    import json
    from pricebot import installments as I
    from pricebot.stores.vodafone import Vodafone, CHECKED_AT, zero_plans, provider_name
    v = Vodafone(None, "x")
    p = _prod("vodafone", "1", "Samsung Galaxy S26 FE 512GB", 50999, category="mobiles")
    p.installment = I.encode(("فودافون", 12))
    v.apply_plans([p], now=CHECKED_AT + 86400)
    plan = I.decode(p.installment)
    assert plan[1] == 18 and dict(plan[3])["الإمارات دبي الوطني"] == 12 and dict(plan[3])["CIB"] == 18 and dict(plan[3])["بنك مصر"] == 18
    old = _prod("vodafone", "2", "Samsung Galaxy S26 FE 512GB", 50999, category="mobiles")
    old.installment = I.encode(("فودافون", 12))
    v.apply_plans([old], now=CHECKED_AT + 30 * 86400)          # a month later: back to the product page's 12
    assert I.decode(old.installment)[1] == 12
    table = {"bankInstallments": [
        {"bankName": None, "logo": "https://x/MISR-2.png?c=1", "redirectionUrl": "installments-info/banq-misr",
         "plans": [{"months": 18, "interest": "0.0%", "fees": "0.0%", "installmentAmount": 2833.28, "minTransactions": 1500},
                   {"months": 24, "interest": "0.0%", "fees": "21.5%", "installmentAmount": 2124.96}]},
        {"bankName": "NBE Bank", "plans": [{"months": 12, "interest": "15.0%", "fees": "0.0%", "installmentAmount": 4888}]}]}
    assert zero_plans(table, 50999) == [("بنك مصر", 18, 1500.0)]   # 24 months has 21.5% fees, NBE has interest


def test_my_bank_installments():
    from pricebot import installments as I
    vf = I.best([("بنك مصر", 18), ("CIB", 18), ("الإمارات دبي الوطني", 24)])
    assert I.bank_months(vf, "CIB") == 18 and I.bank_months(vf, "QNB") is None and I.bank_months(vf, None) is None
    assert I.bank_months(("بنك مصر", 12, (6, 12), ()), "بنك مصر") == 12
    assert I.line(vf, 51000, short=True, bank="CIB") == "💳 بكارتك CIB لحد 18 شهر بدون فوايد (2,833/شهر)"
    assert "🏦 بكارتك CIB: لحد <b>18 شهر</b> = <b>2,833 ج.م</b>" in I.line(vf, 51000, bank="CIB")
    assert "QNB مش من البنوك" in I.line(vf, 51000, bank="QNB")
    assert "🏦" not in I.line(vf, 51000)
    assert I.line(("بنك مصر", 12, (6, 12), ()), 12000, short=True, bank="CIB") == "💳 لحد 12 شهر بدون فوايد بكارت بنك مصر بس، مش CIB"
    assert "مش بكارت QNB" in I.line(vf, 51000, short=True, bank="QNB")
    assert I.line(("فرصة", 6, (6,), ()), 12000, short=True, bank="CIB") == "💳 لحد 6 شهور بدون فوايد مع فرصة (2,000/شهر)"
    db = DB(":memory:")
    db.ensure_user(5)
    db.set_user(5, bank="CIB")
    assert db.user(5)["bank"] == "CIB"


def test_orange_banks():
    from pricebot import installments as I
    from pricebot.stores.orange import zero_lengths, _plan
    data = {"PremierInstallments": [{"Title": "Orange Taqseet", "Durations": [{"Months": 24, "AdminFees": 0, "Interest": 0}]}],
            "BankInstallments": [{"Title": "CIB", "Durations": [{"Months": 18, "AdminFees": 0, "Interest": 0}]},
                                 {"Title": "National Bank of Egypt", "Durations": [{"Months": 6, "AdminFees": 0, "Interest": 0},
                                                                                   {"Months": 12, "AdminFees": 5, "Interest": 0}]}]}
    L = zero_lengths(data)
    assert sorted(L) == [6, 18, 24] and dict(L.per) == {"تقسيط أورنج": 24, "CIB": 18, "البنك الأهلي": 6}
    plan = I.decode(I.encode(_plan({"InstallmentPrice": {"Price": 2125, "Month": 24}}, 51000, L)))
    assert plan[0] == "تقسيط أورنج" and I.bank_months(plan, "CIB") == 18 and I.bank_months(plan, "البنك الأهلي") == 6


def test_monthly_budget():
    from pricebot.query import parse_monthly
    assert parse_monthly("موبايل قسطه 2000 في الشهر") == (2000.0, "موبايل")
    assert parse_monthly("ايفون قسط 5 الاف في الشهر") == (5000.0, "ايفون")
    assert parse_monthly("سامسونج بقسط 3000 شهريا") == (3000.0, "سامسونج")
    assert parse_monthly("s26 تقسيط")[0] is None and parse_monthly("A57 256")[0] is None
    db = DB(":memory:")
    a = _prod("orange", "1", "Samsung Galaxy S26 256GB", 52000, category="mobiles")
    a.installment = "تقسيط أورنج|24|6,12,24|تقسيط أورنج:24;CIB:24;البنك الأهلي:6"
    b = _prod("noon", "2", "Samsung Galaxy S26 256GB", 50000, category="mobiles")
    c = _prod("orange", "3", "Samsung Galaxy S26 Ultra 512GB", 90000, category="mobiles")
    c.installment = "تقسيط أورنج|24"
    for p in (a, b, c):
        db.record(p)
    from pricebot import installments as I
    def score(r, bank=None):
        plan = db.installment(r)
        m = plan and (I.bank_months(plan, bank) or plan[1])
        return r["last_price"] / m if m and r["last_price"] / m <= 2500 else None
    _, models = db.budget_search("موبايل", None, 2500 * 36, score=score)
    assert [m["row"]["store"] for m in models] == ["orange"]          # the S26 at Orange, not Noon's cash price
    assert I.bank_months(db.installment(models[0]["row"]), "البنك الأهلي") == 6


def test_monthly_watch():
    db = DB(":memory:")
    sc = Scanner(Config(), db, {}, None)
    sent = []

    async def notify(chat, k, monthly, row, months):
        sent.append((row["title"], months))
    sc.monthly_notify = notify

    async def plain(*a):
        pass
    sc.keyword_notify = plain
    db.ensure_user(1)
    db.set_user(1, bank="CIB")
    db.add_keyword(1, "موبايل قسطه 2500 في الشهر", None, None)
    a = _prod("orange", "1", "Samsung Galaxy A57 256GB", 36000, category="mobiles")
    a.installment = "تقسيط أورنج|24|12,24|تقسيط أورنج:24;CIB:24"
    db.record(a)
    asyncio.run(sc.scan_keywords())
    assert sent == []                                    # the first look only remembers what fits already
    b = _prod("orange", "2", "Samsung Galaxy S26 256GB", 52000, category="mobiles")
    b.installment = "تقسيط أورنج|24|12,24|تقسيط أورنج:24;CIB:24;البنك الأهلي:6"
    db.record(b)
    asyncio.run(sc.scan_keywords())
    assert sent == [("Samsung Galaxy S26 256GB", 24)]
    asyncio.run(sc.scan_keywords())
    assert len(sent) == 1                                # told once
    db.set_user(1, bank="البنك الأهلي")
    c = _prod("orange", "3", "Samsung Galaxy S26 Plus 256GB", 58000, category="mobiles")
    c.installment = "تقسيط أورنج|24|12,24|تقسيط أورنج:24;البنك الأهلي:6"
    db.record(c)
    asyncio.run(sc.scan_keywords())
    assert len(sent) == 1                                # 58000 / 6 months is not 2500 a month on that card


def test_installment_map():
    db = DB(":memory:")
    for sku, title, price, inst in (("1", "Samsung Galaxy A57 256GB", 36000, "تقسيط أورنج|24|12,24|تقسيط أورنج:24;CIB:24;البنك الأهلي:6"),
                                    ("2", "Samsung Galaxy S26 256GB", 52000, "تقسيط أورنج|24|12,24|تقسيط أورنج:24;CIB:24"),
                                    ("3", "Samsung Galaxy A17 128GB", 9000, "بنك مصر|12|6,12"),
                                    ("4", "Samsung Galaxy S26 Ultra 512GB", 90000, None)):
        p = _prod("orange", sku, title, price, category="mobiles")
        p.installment = inst
        db.record(p)
    tiers = dict(db.installment_map())
    assert [m["row"]["title"] for m in tiers[1000]] == ["Samsung Galaxy A17 128GB"]
    assert [m["row"]["title"] for m in tiers[1500]] == ["Samsung Galaxy A57 256GB"]
    assert [m["row"]["title"] for m in tiers[2500]] == ["Samsung Galaxy S26 256GB"]
    cib = dict(db.installment_map("CIB"))
    assert 1000 not in cib                                # the A17 offer is Banque Misr only... with no bank list
    nbe = dict(db.installment_map("البنك الأهلي"))
    assert [m["months"] for m in nbe[7000]] == [6]        # 36000 over 6 months on that card


def test_market_index():
    from pricebot import market
    from pricebot.messages import market_text
    db = DB(":memory:")
    now = int(time.time())
    for i in range(40):
        brand = "Samsung" if i % 2 else "Xiaomi"
        old = 10000 + i * 100
        new = old * (0.9 if brand == "Xiaomi" else 1.0)          # Xiaomi got 10% cheaper, Samsung didn't move
        db.record(_prod("jumia", f"s{i}", f"{brand} Phone Model{i} 128GB", old, category="mobiles"), now - 2 * DAY)
        db.record(_prod("jumia", f"s{i}", f"{brand} Phone Model{i} 128GB", new, category="mobiles"), now - 3600)
    db.record(_prod("jumia", "new", "Xiaomi Brand New 128GB", 500, category="mobiles"), now - 3600)   # new: not counted
    idx = market.index(db, now=now)
    label, days, median, mean, n, up, down = idx["windows"][0]
    assert days == 1 and n == 40 and down == 20 and up == 0 and abs(mean + 5) < 0.01
    brands = dict((b, ch) for b, ch, _ in idx["brands"])
    assert abs(brands["xiaomi"] + 10) < 0.01 and abs(brands["samsung"]) < 0.01
    assert "رخصت" in market_text(idx) and len(idx["series"]) >= 3


def test_longer_installment_alert():
    db = DB(":memory:")
    sc = Scanner(Config(), db, {}, None)
    p = _prod("vodafone", "1", "Samsung Galaxy S26 256GB", 51999, category="mobiles")
    p.installment = "فودافون|12"
    db.record(p)
    before = db.installment(db.product(p.key))[1]
    assert sc._longer_installment(p.key, before) is None            # nothing changed
    p.installment = "الإمارات دبي الوطني|24|6,12,18,24|الإمارات دبي الوطني:24;CIB:18"
    db.record(p)
    msg = sc._longer_installment(p.key, before)
    assert msg and "لحد 24 شهر" in msg and "كان لحد 12 شهر" in msg and "2,167" in msg
    assert sc._longer_installment(p.key, before) is None            # told once


def test_installment_digest():
    from pricebot.messages import installment_digest_text
    db = DB(":memory:")
    now = int(time.time())
    p = _prod("vodafone", "1", "Samsung Galaxy S26 256GB", 51999, category="mobiles")
    p.installment = "فودافون|12"
    db.record(p, now - 2 * DAY)
    q = _prod("orange", "2", "Samsung Galaxy A57 256GB", 36000, category="mobiles")
    q.installment = "تقسيط أورنج|24"
    db.record(q, now - 2 * DAY)
    p.installment = "الإمارات دبي الوطني|24|6,12,18,24|الإمارات دبي الوطني:24;CIB:18"
    db.record(p)
    db.record(q)                                          # same plan: not an event
    longer = db.longer_installments(now - DAY)
    assert [(r["key"], b, a) for r, b, a in longer] == [("vodafone:1", 12, 24)]
    text = installment_digest_text(longer, db.installment_map(tiers=(1000, 2000, 3000)))
    assert "تقسيط اتمد" in text and "لحد <b>24 شهر</b> (كان 12)" in text and "لحد 2,000" in text
    assert installment_digest_text([], []) is None


def test_fake_discounts():
    from pricebot import market
    from pricebot.messages import fake_text
    db = DB(":memory:")
    a = _prod("twob", "1", "Samsung Galaxy A17 128GB", 13999, list_price=19799, category="mobiles")
    b = _prod("jumia", "2", "Samsung Galaxy A17 128GB", 12999, category="mobiles")
    c = _prod("twob", "3", "Samsung Galaxy A57 256GB", 30000, list_price=40000, category="mobiles")
    d = _prod("jumia", "4", "Samsung Galaxy A57 256GB", 32000, category="mobiles")   # the discount is real here
    e = _prod("twob", "5", "Samsung Galaxy A07 64GB", 6000, list_price=9000, category="mobiles")
    f = _prod("alsheikh", "6", "Samsung Galaxy A07 64GB (مش مدفوع الضريبة)", 5000, category="mobiles")
    for p in (a, b, c, d, e, f):
        db.record(p)
    db.con.execute("UPDATE products SET tax='unpaid' WHERE key='alsheikh:6'")
    fakes = market.fake_discounts(db)
    assert [x["row"]["key"] for x in fakes] == ["twob:1"]
    assert fakes[0]["other_store"] == "jumia" and round(fakes[0]["claimed"]) == 29
    text = fake_text(fakes, [])
    assert "خصم 29%" in text and "12,999" in text


def test_fake_discount_in_results():
    from pricebot.messages import price_text
    db = DB(":memory:")
    db.record(_prod("twob", "1", "Samsung Galaxy A17 128GB", 13999, list_price=19799, category="mobiles"))
    db.record(_prod("jumia", "2", "Samsung Galaxy A17 128GB", 12999, category="mobiles"))
    db.record(_prod("noon", "3", "Samsung Galaxy A57 256GB", 30000, list_price=40000, category="mobiles"))
    text = price_text("galaxy", db.search("galaxy"), {}, {})
    assert text.count("🎭") == 1 and "<s>40,000" in text


def test_store_ranking():
    from pricebot import market
    from pricebot.messages import ranking_text
    db = DB(":memory:")
    for i in range(12):
        db.record(_prod("jumia", f"j{i}", f"Samsung Galaxy A{10 + i} 128GB", 10000, category="mobiles"))
        db.record(_prod("twob", f"t{i}", f"Samsung Galaxy A{10 + i} 128GB", 11000 if i < 9 else 10000, category="mobiles"))
    rank = market.store_ranking(db)
    assert rank["models"] == 12
    stores = {s: (w, t, n) for s, w, t, n, _ in rank["stores"]}
    assert stores["jumia"] == (9, 3, 12) and stores["twob"] == (0, 3, 12)
    assert rank["stores"][0][0] == "jumia"
    assert "🥇 <b>Jumia</b>: الأرخص في 100%" in ranking_text(rank, [("twob", 3, 5)])


def test_trending_searches():
    from pricebot.messages import trending_text
    db = DB(":memory:")
    db.record(_prod("jumia", "1", "Samsung Galaxy A57 256GB", 30000, category="mobiles"))
    for chat in (1, 2, 3):
        db.log_search("A57", chat)
    db.log_search("a57 ", 1)                                  # the same person the same day: once
    db.log_search("S26 Ultra", 1)
    assert db.trending() == [("a57", 3), ("s26 ultra", 1)]
    assert all("1" != w and "2" != w for (w,) in db.con.execute("SELECT who FROM searches"))
    text = trending_text([("a57", 3, db.search("a57")[0]), ("s26 ultra", 1, None)])
    assert "1. <b>a57</b> (3 بحث)" in text and "30,000" in text


def test_weekly_market_text():
    from pricebot.messages import weekly_market_text
    rank = {"models": 50, "stores": [("alsheikh", 20, 5, 40, 2.0), ("jumia", 30, 5, 70, 4.0), ("twob", 5, 5, 50, 9.0)]}
    idx = {"windows": [("آخر أسبوع", 7, -1.0, -1.2, 500, 40, 120)]}
    text = weekly_market_text(rank, [("twob", 30, 40), ("jumia", 0, 10)], idx)
    assert "رخصت (-1.20% آخر أسبوع)" in text and "Jumia 50%" in text and "2B 75%" in text and "Jumia 0%" not in text
    assert weekly_market_text({"stores": []}, [], {}) == ""


def test_webapp_export():
    import json, tempfile, os
    from pricebot import webexport
    db = DB(":memory:")
    db.record(_prod("twob", "1", "Samsung Galaxy A17 128GB", 13999, list_price=19799, category="mobiles"))
    db.record(_prod("jumia", "2", "Samsung Galaxy A17 128GB", 12999, category="mobiles"))
    p = _prod("orange", "3", "Samsung Galaxy A17 128GB", 13500, category="mobiles")
    p.installment = "تقسيط أورنج|24|12,24|تقسيط أورنج:24;CIB:24"
    db.record(p)
    db.ensure_user(843589338)
    db.log_search("a17", 843589338)
    path = webexport.write(db, tempfile.mkdtemp())
    raw = open(path, encoding="utf-8").read()
    d = json.loads(raw)
    m = d["models"][0]
    assert [o["s"] for o in m["o"]] == ["jumia", "orange", "twob"]
    assert [o["f"] for o in m["o"]] == [False, False, True]          # 2B's 29% off: Jumia sells it for less
    assert m["o"][1]["i"].startswith("تقسيط أورنج|24")
    assert "843589338" not in raw and "a17\"" not in raw.lower().replace("a17 128", "")   # no users, no searches


def test_webapp_publish():
    import subprocess, tempfile
    from pathlib import Path
    from pricebot import webpublish
    base = Path(tempfile.mkdtemp())
    remote = base / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    src = base / "webapp"
    src.mkdir()
    (src / "index.html").write_text("<html></html>")
    (src / "data.json").write_text('{"models": []}')
    os.environ.update({"SYNC_REMOTE": str(remote), "PAGES_DIR": str(base / "pages"), "WEBAPP_PUBLISH": "1"})
    try:
        assert webpublish.enabled()
        assert webpublish.publish(str(src)) and webpublish.publish(str(src))
        files = subprocess.run(["git", "-C", str(remote), "ls-tree", "--name-only", "gh-pages"],
                               capture_output=True, text=True).stdout.split()
        assert sorted(files) == [".nojekyll", "data.json", "index.html"]
        count = subprocess.run(["git", "-C", str(remote), "rev-list", "--count", "gh-pages"],
                               capture_output=True, text=True).stdout.strip()
        assert count == "1"                                   # replaced, not piled up
    finally:
        for k in ("SYNC_REMOTE", "PAGES_DIR", "WEBAPP_PUBLISH"):
            os.environ.pop(k, None)


def test_model_watch():
    db = DB(":memory:")
    db.record(_prod("twob", "1", "Samsung Galaxy A17 128GB", 13999, category="mobiles"))
    db.record(_prod("jumia", "2", "Samsung Galaxy A17 128GB", 12999, category="mobiles"))
    mk = db.con.execute("SELECT model_key FROM products WHERE key='jumia:2'").fetchone()[0]
    assert mk and db.model_by_id(db.model_id(mk)) == mk
    low = db.model_low(mk)
    assert low["store"] == "jumia"
    db.ensure_user(5)
    db.add_model_watch(5, mk, "Galaxy A17", low["last_price"])
    sc = Scanner(Config(), db, {}, None)
    got = []
    async def notify(chat, w, row, back=False):
        got.append((chat, row["store"], row["last_price"]) + (("back",) if back else ()))
    sc.model_notify = notify
    assert asyncio.run(sc.scan_model_watches()) == 0                 # nothing cheaper yet
    db.record(_prod("twob", "1", "Samsung Galaxy A17 128GB", 13000, category="mobiles"))
    assert asyncio.run(sc.scan_model_watches()) == 0                 # 2B dropped, still above the low
    db.record(_prod("twob", "1", "Samsung Galaxy A17 128GB", 12499, category="mobiles"))
    assert asyncio.run(sc.scan_model_watches()) == 1
    assert got == [(5, "twob", 12499)]
    assert asyncio.run(sc.scan_model_watches()) == 0                 # told once
    assert db.model_watches(5)[0]["best"] == 12499
    db.mark_out_of_stock(_prod("twob", "1", "Samsung Galaxy A17 128GB", 12499, category="mobiles"))                               # sold out: the low is Jumia's again, no alert
    assert asyncio.run(sc.scan_model_watches()) == 0
    db.mark_out_of_stock(_prod("jumia", "2", "Samsung Galaxy A17 128GB", 12999, category="mobiles"))                              # sold out everywhere
    assert db.model_low(mk) is None and asyncio.run(sc.scan_model_watches()) == 0
    db.record(_prod("jumia", "2", "Samsung Galaxy A17 128GB", 13499, category="mobiles"))
    assert asyncio.run(sc.scan_model_watches()) == 1 and got[-1] == (5, "jumia", 13499, "back")   # back, dearer
    assert asyncio.run(sc.scan_model_watches()) == 0
    db.remove_model_watch(5, mk)
    assert not db.model_watches(5)


def test_webapp_search_files():
    import json, tempfile
    from pricebot import webexport
    assert webexport.words("الثلاجة توشيبا 14 قدم من شارب") == ["ثلاجه", "توشيبا", "14", "قدم", "شارب"]
    db = DB(":memory:")
    db.record(_prod("jumia", "1", "ثلاجة توشيبا نو فروست 14 قدم", 21999, category="ثلاجات وديب فريزر"))
    db.record(_prod("twob", "2", "ثلاجة توشيبا نو فروست 14 قدم", 20999, category="ثلاجات وديب فريزر"))
    db.record(_prod("jumia", "3", "غسالة توشيبا 8 كيلو", 15999, category="غسالات"))
    folder = tempfile.mkdtemp()
    webexport.write(db, folder)
    meta = json.load(open(f"{folder}/data.json", encoding="utf-8"))["search"]
    shard = json.load(open(f"{folder}/s/i/{webexport.key_of('توشيبا')}.json", encoding="utf-8"))
    ids = []
    for d in shard["توشيبا"]:
        ids.append(d if not ids else ids[-1] + d)
    recs = json.load(open(f"{folder}/s/c/0.json", encoding="utf-8"))
    got = sorted((recs[i][0], recs[i][1], meta["stores"][recs[i][2]], recs[i][6]) for i in ids)
    assert got == [("ثلاجة توشيبا نو فروست 14 قدم", 20999, "twob", 2), ("غسالة توشيبا 8 كيلو", 15999, "jumia", 1)]
    assert meta["cats"][recs[meta["starts"][1]][5]] == meta["cats"][1]


def test_block_pause_saved_and_grows():
    import httpx
    from pricebot.stores.base import Store, StoreBlocked
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(503 if len(calls) <= 2 else 200, text="ok")

    class S(Store):
        name, label, block_cooldown, min_delay, max_delay = "amazon", "Amazon.eg", 3600, 0, 0
    db = DB(":memory:")

    async def run():
        st = S(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        Scanner(Config(), db, {"amazon": st}, None)
        for expect in (1, 2):
            try:
                await st._get("https://www.amazon.eg/x")
            except StoreBlocked:
                pass
            assert st.block_streak == expect
            saved = float(db.meta_get("blocked:amazon"))
            assert abs(saved - (time.time() + 3600 * expect)) < 5      # 1 h, then 2 h, saved at once
            st.blocked_until = 0                                       # the pause is over
        st2 = S(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        Scanner(Config(), db, {"amazon": st2}, None)                   # a restart keeps the streak
        assert st2.block_streak == 2 and st2.blocked
        st2.blocked_until = 0
        assert await st2._get("https://www.amazon.eg/x") == "ok"
        assert st2.block_streak == 0 and db.meta_get("blockstreak:amazon") == "0"
    asyncio.run(run())


def test_amazon_prices_from_pricena_while_paused():
    class Paused:
        blocked = True
        blocked_until = time.time() + 3600
    db = DB(":memory:")
    sc = Scanner(Config(), db, {"amazon": Paused()}, None)
    noon = _prod("noon", "n1", "Samsung Galaxy A17 128GB", 12999, category="mobiles")
    noon.url = "https://eg.pricena.com/en/product/samsung-galaxy-a17"
    noon.peers = [("Amazon EG", 12499), ("Egypt Laptop", 13500)]
    other = _prod("noon", "n2", "Redmi 15C", 6999, category="mobiles")
    got = sc.amazon_from_pricena([noon, other])
    assert [(p.key, p.price, p.url) for p in got] == [("amazon:pz-n1", 12499, noon.url)]
    db.record(got[0])
    Paused.blocked = False
    assert sc.amazon_from_pricena([noon]) == []                      # Amazon answers: nothing from Pricena
    sc.retire_pricena_amazon()
    assert db.con.execute("SELECT last_seen FROM products WHERE key='amazon:pz-n1'").fetchone()[0] < time.time() - 2 * 86400


def test_retry_after_respected():
    import httpx
    from pricebot.stores.base import Store, StoreBlocked

    class S(Store):
        name, label, block_cooldown, min_delay, max_delay = "x", "X", 3600, 0, 0

    async def run():
        st = S(httpx.AsyncClient(transport=httpx.MockTransport(
            lambda req: httpx.Response(429, headers={"Retry-After": "36000"}))))
        try:
            await st._get("https://x.test/")
        except StoreBlocked:
            pass
        assert st.blocked_until > time.time() + 35000                 # 10 h asked, not our 1 h
    asyncio.run(run())


def test_one_dear_store_is_not_a_big_deal():
    db = DB(":memory:")
    db.record(_prod("orange", "1", "Honor X6c 6/256 GB", 8530, category="mobiles"))
    db.record(_prod("amazon", "2", "Honor X6c 6/256 GB", 15300, category="mobiles"))
    sc = Scanner(Config(), db, {}, None)
    p = _prod("orange", "1", "Honor X6c 6/256 GB", 8530, category="mobiles")
    assert sc.saving_pct(p, analyze(db, p)) <= 15                     # one overpriced listing proves little
    db.record(_prod("jumia", "3", "Honor X6c 6/256 GB", 11000, category="mobiles"))
    assert sc.saving_pct(p, analyze(db, p)) > 20                      # two stores agree: a real gap
    deals = sc.deals_for_app()
    top = deals["phones"][0]
    assert top["s"] == "orange" and top["o"] == ["jumia", 11000] and "أرخص من باقي المتاجر" in top["y"]


def test_out_of_stock_is_no_offer():
    import tempfile
    from pricebot import sync
    db = DB(":memory:")
    for st, pr in (("orange", 32199), ("jumia", 39000), ("mobilaty", 39500)):
        db.record(_prod(st, "s25", "Samsung Galaxy S25 FE 5G 256 GB", pr, category="mobiles"))
    sc = Scanner(Config(), db, {}, None)
    assert sc.top_deals(limit=5)[0][0].store == "orange"
    gone = _prod("orange", "s25", "Samsung Galaxy S25 FE 5G 256 GB", 32199, category="mobiles")
    gone.in_stock = False
    db.mark_out_of_stock(gone)
    assert all(p.store != "orange" for p, _ in sc.top_deals(limit=5))        # "غير متوفر": no deal
    mk = db.product("orange:s25")["model_key"]
    assert db.model_low(mk)["store"] == "jumia"
    assert all(o["s"] != "orange" for m in __import__("pricebot.webexport").webexport.build(db)["models"] for o in m["o"])
    db.record(_prod("orange", "s25", "Samsung Galaxy S25 FE 5G 256 GB", 31999, category="mobiles"))   # back
    assert db.model_low(mk)["store"] == "orange" and db.product("orange:s25")["oos_at"] is None
    # an older "in stock" from the other copy doesn't undo a newer "out of stock"
    with tempfile.TemporaryDirectory() as tmp:
        a, b = DB(os.path.join(tmp, "a.db")), DB(os.path.join(tmp, "b.db"))
        now = int(time.time())
        b.record(_prod("orange", "x", "Honor X9d 512GB", 15000, category="mobiles"), now - 3600)
        a.record(_prod("orange", "x", "Honor X9d 512GB", 15000, category="mobiles"), now - 7200)
        p = _prod("orange", "x", "Honor X9d 512GB", 15000, category="mobiles")
        a.mark_out_of_stock(p, now)
        b.con.commit(); b.con.close()
        sync.merge_into(a, os.path.join(tmp, "b.db"))
        assert a.product("orange:x")["oos_at"] == now and a.product("orange:x")["last_seen"] < now - 2 * 86400
        a.con.close()


def test_new_stores_raya_tradeline_kimo():
    import json as _j
    from pricebot.stores import Raya, Tradeline, Kimo, TwoB
    from pricebot.stores.raya import nuxt_data
    # Nuxt's flat list: every value inside an object or list is the index of another item
    def devalue(root):
        arr = []
        def put(v):
            arr.append(None); i = len(arr) - 1
            arr[i] = {k: put(x) for k, x in v.items()} if isinstance(v, dict) else [put(x) for x in v] if isinstance(v, list) else v
            return i
        put(root); return arr
    phone = lambda name, key, stock, price, inst=None: {
        "name": name, "url_key": key, "sku": key, "stock_status": stock, "categories": [{"name": "موبايلات", "url_key": "smartphones"}],
        "price_range": {"minimum_price": {"final_price": {"value": price}, "regular_price": {"value": price * 1.25}}},
        "installments": inst}
    items = devalue({"data": {"list": [
        phone("ريلمى C85 بشريحتين اتصال، 256 جيجابايت، 8 جيجا رام", "realme-c85-256", "IN_STOCK", 15999,
              {"installment_data": [{"method_name": "Raya", "plans": [{"months": 10, "interest": 16, "down_payment": 0},
                                                                     {"months": 6, "interest": 0, "down_payment": 0}]}]}),
        phone("سامسونج جالكسي A57 5G، 256 جيجابايت", "samsung-a57", "OUT_OF_STOCK", 19999)],
        "connection": {"total_pages": 17, "current_page": 1}}})
    html = '<script type="application/json" id="__NUXT_DATA__">' + _j.dumps(items, ensure_ascii=False) + "</script>"
    assert nuxt_data(html)["data"]["connection"]["total_pages"] == 17
    r = Raya(None, "x")
    got, total = r.parse_listing(html, phones=True)
    assert total == 17 and len(got) == 2
    c85, a57 = got
    assert c85.price == 15999 and c85.list_price is None            # "regular" = final x 1.25: no fake discount
    assert c85.category == "mobiles" and c85.in_stock and c85.url.endswith("/ar/realme-c85-256")
    assert c85.installment is None                          # its own plans leave out a fee: never told as 0%
    assert not a57.in_stock
    # Shopify stores: used items skipped, sold-out versions kept as "out of stock", own types mapped
    feed = {"products": [
        {"title": "Apple iPhone 17 (256GB)", "handle": "ip17", "product_type": "MOBILE PHONE", "vendor": "Apple",
         "variants": [{"id": 1, "price": "50000.00", "available": False, "title": "Black"}]},
        {"title": "Dell Latitude 5420 Used Laptop", "handle": "d", "product_type": "USED LAPTOP",
         "variants": [{"id": 2, "price": "9000.00", "available": True, "title": "Default Title"}]},
        {"title": "Laut Shield case for iPhone 18 Pro", "handle": "c", "product_type": "Accessories",
         "variants": [{"id": 3, "price": "1500.00", "available": True, "title": "Default Title"}]}]}
    k = Kimo(None, "x").parse_feed(_j.dumps(feed), sold_out_too=True)
    assert [p.sku for p in k] == ["1", "3"] and k[0].category == "mobiles" and not k[0].in_stock
    t = Tradeline(None, "x").parse_feed(_j.dumps(feed), sold_out_too=True)
    from pricebot.catalog import section_for
    assert section_for(t[-1].title, t[-1].category) == "إكسسوارات موبايل"
    # 2B: an "unavailable" listing comes back marked, not dropped
    li = ('<li class="product-item"><a class="product-item-link" href="https://2b.com.eg/ar/x.html">Galaxy S25 FE 256GB</a>'
          '<span data-price-type="finalPrice" data-price-amount="32000"></span><div class="stock unavailable"></div></li>')
    p2 = TwoB(None, "x").parse_listing(li)
    assert len(p2) == 1 and not p2[0].in_stock


def test_xiaomi_note_is_redmi_note():
    from pricebot.verify import model_key
    a = model_key("xiaomi", "شاومي نوت 17 برو بشريحتين اتصال، 256 جيجابايت، 12 جيجا رام، شبكة الجيل الخامس - سماوي")
    b = model_key("xiaomi", "Xiaomi Redmi Note 17 Pro 5G 12/256 GB")
    assert a == b == "xiaomi|redminote17pro5g|256", (a, b)
    assert model_key("xiaomi", "Xiaomi Redmi Note 17 Pro Max 12/256GB") == model_key("xiaomi", "Redmi Note 17 Pro Max 5G 256GB")
    assert model_key("xiaomi", "Redmi Note 17 Pro 8/256GB") != model_key("xiaomi", "Redmi Note 17 Pro 5G 8/256GB")  # Pro has a 4G


def test_shopify_stores_share_one_gate():
    import asyncio as _a
    from pricebot.stores import dream2000 as d2, Tradeline, Kimo
    times = []
    class Fake:
        async def get(self, url, **kw):
            times.append(time.time())
            class R:
                status_code = 200; text = "{}"; headers = {}
                def raise_for_status(self): pass
            return R()
    old = d2.SHOPIFY_GAP
    d2.SHOPIFY_GAP = 0.3
    try:
        a, b = Tradeline(Fake(), "x"), Kimo(Fake(), "x")
        for s in (a, b):
            s.min_delay = s.max_delay = 0
            s.is_challenge = lambda r: False
        async def go():
            await _a.gather(a._get("https://t/1"), b._get("https://k/1"), a._get("https://t/2"))
        _a.run(go())
    finally:
        d2.SHOPIFY_GAP = old
    times.sort()
    assert all(y - x >= 0.28 for x, y in zip(times, times[1:])), times     # never two Shopify requests together


def test_app_drop_is_same_store_only():
    from pricebot import webexport
    db = DB(":memory:")
    now = int(time.time())
    db.record(_prod("jumia", "a", "Samsung Galaxy A17 5G 8/256 GB", 18999, category="mobiles"), now - 30 * 3600)
    db.record(_prod("jumia", "a", "Samsung Galaxy A17 5G 8/256 GB", 17799, category="mobiles"), now - 3600)
    db.record(_prod("btech", "b", "Samsung Galaxy A17 5G 8/256 GB", 19500, category="mobiles"), now - 3600)  # new today
    m = webexport.build(db, now)["models"][0]
    offers = {o["s"]: o for o in m["o"]}
    assert offers["jumia"]["y"] == 18999 and offers["btech"]["y"] is None   # no "yesterday" for a new listing
    assert all("_k" not in o for o in m["o"])
    assert offers["jumia"]["a"] == 0                                         # seen an hour ago: fresh
    db.record(_prod("twob", "c", "Samsung Galaxy A17 5G 8/256 GB", 18000, category="mobiles"), now - 10 * 3600)
    offers = {o["s"]: o for o in webexport.build(db, now)["models"][0]["o"]}
    assert offers["twob"]["a"] == 10


def test_sync_clears_stale_git_locks():
    import tempfile
    from pathlib import Path as _P
    from pricebot.sync import clear_stale_locks
    with tempfile.TemporaryDirectory() as tmp:
        g = _P(tmp) / ".git"; g.mkdir()
        old, new = g / "shallow.lock", g / "index.lock"
        old.write_text("x"); new.write_text("x")
        os.utime(old, (time.time() - 3600, time.time() - 3600))
        assert clear_stale_locks(_P(tmp)) == ["shallow.lock"] and new.exists() and not old.exists()


def test_sync_skips_download_of_a_copy_it_has_seen():
    import tempfile, subprocess as sp
    from pathlib import Path as _P
    from pricebot import sync
    with tempfile.TemporaryDirectory() as tmp:
        (_P(tmp) / ".git").mkdir()
        calls = []
        class R:
            def __init__(s, out=""): s.stdout, s.stderr, s.returncode = out, "", 0
        def fake(work, *a, **k):
            calls.append(a[0])
            if a[0] == "ls-remote": return R("abc123\trefs/heads/data")
            raise sp.TimeoutExpired("git", 300)
        old = (sync._git, sync._workdir, sync._remote)
        sync._git, sync._workdir, sync._remote = fake, (lambda: _P(tmp)), (lambda: "https://x")
        try:
            sync._seen(_P(tmp), "abc123")
            assert sync.fetch(0) is None and calls == ["ls-remote"]          # already have it: no download
            sync._seen(_P(tmp), "old")
            assert sync.fetch(0) is None and calls[-1] == "fetch"           # slow GitHub: no crash
        finally:
            sync._git, sync._workdir, sync._remote = old


def test_old_cheapest_price_is_refreshed_from_its_page():
    import asyncio, tempfile
    from pricebot.scanner import Scanner
    with tempfile.TemporaryDirectory() as tmp:
        db = DB(os.path.join(tmp, "t.db"))
        now = time.time()
        old = _prod("jumia", "a1", "Samsung Galaxy A08 4/64 GB", 9497, category="mobiles")
        db.record(old, now - 20 * 3600)                                     # cheapest, but 20 hours old
        db.record(_prod("twob", "b1", "Samsung Galaxy A08 4/64 GB", 9999, category="mobiles"), now - 600)
        db.record(_prod("jumia", "a2", "Samsung Galaxy A17 8/256 GB", 15000, category="mobiles"), now - 20 * 3600)
        db.record(_prod("twob", "b2", "Samsung Galaxy A17 8/256 GB", 14000, category="mobiles"), now - 600)
        stale = db.stale_best_offers(now=now)
        assert [r["key"] for r in stale] == [old.key]                       # A17's old Jumia price isn't the cheapest
        class Fake:
            label, blocked = "Jumia", False
            def owns(self, u): return True
            async def fetch(self, u):
                import dataclasses
                return dataclasses.replace(old, sku="other-id", price=10447)  # the page: dearer now
        sc = Scanner.__new__(Scanner)
        sc.db, sc.stores = db, {"jumia": Fake()}
        got = asyncio.run(sc.refresh_stale_best())
        assert len(got) == 1
        row = db.product(old.key)
        assert row["last_price"] == 10447 and now - row["last_seen"] < 60     # same row, fresh, real price
        assert db.stale_best_offers(now=time.time()) == []
        # a Shopify store's whole catalogue comes from products.json: its pages are never opened (429s)
        db.record(_prod("kimo", "k1", "Samsung Galaxy A26 8/256 GB", 11000, category="mobiles"), time.time() - 20 * 3600)
        db.record(_prod("twob", "b3", "Samsung Galaxy A26 8/256 GB", 11500, category="mobiles"), time.time() - 600)
        class Never(Fake):
            async def fetch(self, u): raise AssertionError("opened a Shopify page")
        sc.stores = {"kimo": Never()}
        assert asyncio.run(sc.refresh_stale_best()) == []
        db.con.close()


def test_arabic_model_letters_in_search():
    from pricebot.catalog import matches, query_terms
    a57 = "Samsung Galaxy A57 5G 8/256GB"
    assert matches(a57, query_terms("سامسونج اي 57")) and matches(a57, query_terms("جالاكسي ايه 57"))
    assert not matches("Samsung Galaxy A17 5G", query_terms("سامسونج اي 57"))
    assert matches("Samsung Galaxy S25 FE 5G 256", query_terms("اس 25 اف اي"))
    assert matches("سامسونج جالكسي اس 25 اف اي 256", query_terms("اس 25 اف اي"))
    assert not matches("Samsung Galaxy S26 Ultra", query_terms("اس 25"))


def test_handoff_rechecks_a_run_that_just_started():
    import asyncio
    from pricebot import handoff
    started = [{"status": "in_progress", "steps": [{"name": handoff.CHECK_STEP, "status": "completed", "conclusion": "success"},
                                                     {"name": handoff.STANDBY_STEP, "status": "pending", "conclusion": None}]}]
    standing_by = [{"status": "in_progress", "steps": [{"name": handoff.CHECK_STEP, "status": "completed", "conclusion": "success"},
                                                         {"name": handoff.STANDBY_STEP, "status": "in_progress", "conclusion": None}]}]
    answers = iter([{"workflow_runs": [{"id": 1, "status": "in_progress"}]}, {"jobs": started}, {"jobs": standing_by}])
    async def fake_gh(path): return next(answers)
    old = (handoff._gh, handoff.RECHECK_S)
    handoff._gh, handoff.RECHECK_S = fake_gh, 0
    try:
        os.environ.setdefault("SYNC_REPO", "x/y")
        assert asyncio.run(handoff.cloud_is_answering()) is False      # it was only about to stand by
    finally:
        handoff._gh, handoff.RECHECK_S = old


def test_model_key_store_spellings():
    from pricebot.verify import model_key as k
    assert k("Samsung", "Samsung Galaxy A084G, 4GB RAM ,64GB Storage") == k("Samsung", "Samsung Galaxy A08 4/64 GB") == "samsung|a08|64"
    assert k("Oppo", "OPPO  4G A6X، 4 جيجابايت رام، 64 جيجابايت روم") == k("Oppo", "Oppo A6X 4/64GB") == "oppo|a6x|64"
    assert k("Oppo", "اوبو رينو 5G 15F - رامات 12 جيجا - 256 جيجا بايت") == k("Oppo", "Oppo Reno 15F 5G 12/256") == "oppo|reno15f5g|256"
    assert k("Realme", "موبايل C100 4G من ريلمي 256 جيجابايت، رام 8 جيجابايت") == "realme|c100|256"
    assert k("Infinx", "Infinx Smart 20 Dual SIM Mobile 64GB") == "infinix|smart20|64"
    assert k("Samsung", "Samsung Galaxy S25 FE 5G 256 GB") == "samsung|s25fe|256"          # 256 here is the storage
    assert k("Google", "EZVIZ كاميرا CB1 اللاسلكية الداخلية") is None                         # a camera, not a phone
    assert k("Infinix", "Infinix NOTE Edge 8/256 GB") == "infinix|noteedge5g|256"            # not "Edge 8": 8 is the RAM


def test_model_key_arabic_titles_without_brand():
    from pricebot.verify import model_key as k
    assert k(None, "انفنيكس هوت 70 بشريحتين اتصال، 256 جيجابايت، 8 جيجا رام") == "infinix|hot70|256"
    assert k("tecno", "تكنو سبارك جو 3 - رامات 4 جيجا - 128 جيجا بايت") == k("tecno", "Tecno Spark Go 3 4/128") == "tecno|sparkgo3|128"
    assert k("samsung", "موبايل سبارك جو 3 بشاشة سلسة 128 جيجا") == "tecno|sparkgo3|128"     # wrong brand on the listing
    assert k("samsung", "Samsung سامسونج جالاكسي إس 26+ ثنائي الشريحة 5G، 256 جيجابايت") == "samsung|s26plus|256"
    assert k(None, "موبايل جالكسيA27 شبكة الجيل الخامس 5G، مساحة التخزين 128 جيجابايت") == "samsung|a27|128"
    assert k("apple", "Apple iPhone Air 256GB") == "apple|iphoneair|256"
    assert k(None, "اوريكو هارد SSD خارجي 480GB، تخزين قابل للتوسيع لايفون 17 برو ماكس") is None   # fits an iPhone
    assert "جوال" in "سامسونج جوال جالكسي" and k("samsung", "سامسونج جوال جالكسي اس 25 اف اي 256 جيجا") == "samsung|s25fe|256"


def test_todays_drops_for_the_digest():
    from pricebot import webexport
    from pricebot.messages import drops_digest_text
    models = [{"t": "Galaxy A57 8/256", "o": [{"s": "raya", "u": "https://r/a57", "p": 18000, "y": 19000}]},
              {"t": "Redmi 17 4/256", "o": [{"s": "amazon", "u": "https://a/r17", "p": 10999}]},            # no yesterday price
              {"t": "Honor X7d", "o": [{"s": "jumia", "u": "https://j/x", "p": 5000, "y": 12000}]},        # -58%: an error
              {"t": "Oppo A6X", "o": [{"s": "twob", "u": "https://t/o", "p": 9950, "y": 10000}]}]          # -50 EGP: noise
    drops = webexport.todays_drops(models)
    assert [d["t"] for d in drops] == ["Galaxy A57 8/256"] and round(drops[0]["pct"]) == 5
    text = drops_digest_text(drops)
    assert "18,000" in text and "19,000" in text and "Raya Shop" in text and "https://r/a57" in text
    assert drops_digest_text([]) is None


def test_search_folder_swap_survives_a_locked_folder():
    import tempfile
    from pricebot import webexport
    with tempfile.TemporaryDirectory() as d:
        final, tmp = os.path.join(d, "s"), os.path.join(d, "s.tmp")
        os.makedirs(os.path.join(final, "c")); open(os.path.join(final, "c", "0.json"), "w").write("old")
        os.makedirs(os.path.join(tmp, "c")); open(os.path.join(tmp, "c", "0.json"), "w").write("new")
        real = os.replace
        def locked(a, b):
            if a == final: raise PermissionError(5, "Access is denied")
            return real(a, b)
        os.replace = locked
        try:
            webexport._swap_dir(tmp, final, tries=2, wait=0)
        finally:
            os.replace = real
        assert open(os.path.join(final, "c", "0.json")).read() == "new" and not os.path.exists(tmp)


def test_price_reply_says_when_a_price_is_old():
    from pricebot.messages import seen_ago
    now = 1_000_000
    assert seen_ago({"last_seen": now - 600}, now) == ""
    assert seen_ago({"last_seen": now - 5 * 3600}, now) == " (🕒 السعر ده من 5 ساعات)"
    assert seen_ago({"last_seen": now - 30 * 3600}, now) == " (🕒 السعر ده من يوم)"
    assert seen_ago({"last_seen": now - 72 * 3600}, now) == " (🕒 السعر ده من 3 أيام)"
    assert seen_ago({}, now) == ""


def test_a_drop_that_is_going_back_up_is_no_deal():
    import tempfile
    from pricebot.deals import analyze
    with tempfile.TemporaryDirectory() as tmp:
        db = DB(os.path.join(tmp, "t.db"))
        now = int(time.time())
        p = _prod("jumia", "x7d", "Honor X7d 5G 8/256 GB", 30000, category="mobiles")
        for h in (60, 50, 40, 30):
            db.record(_prod("jumia", "x7d", "Honor X7d 5G 8/256 GB", 30000, category="mobiles"), now - h * 3600)
        db.record(_prod("jumia", "x7d", "Honor X7d 5G 8/256 GB", 18155, category="mobiles"), now - 20 * 3600)
        rising = _prod("jumia", "x7d", "Honor X7d 5G 8/256 GB", 18399, category="mobiles")
        db.record(rising, now)
        d = analyze(db, rising, now)
        assert d.drop_vs_avg == 0 and d.best_drop < 5                       # was "-33%" against the 30,000 days
        low = _prod("jumia", "x7d", "Honor X7d 5G 8/256 GB", 18000, category="mobiles")
        db.record(low, now + 60)
        assert analyze(db, low, now + 60).drop_vs_avg > 25                   # a new low still counts
        db.con.close()


def _history(db, p, *points):
    """points: (days ago, price); the last one is the product as it is now."""
    now = int(time.time())
    for ago, price in points:
        p.price = price
        db.record(p, now - int(ago * DAY))
    return p


def test_a_price_nobody_ever_paid_is_no_fall():
    from pricebot.deals import analyze
    db, sc = DB(":memory:"), None
    sc = Scanner(Config(), db, {}, None)
    tea = _history(db, _prod("jumia", "t", "Ahmad Tea شاي", 1), (6, 10000), (5, 10000), (3, 10000), (0, 650))
    d = analyze(db, tea)
    assert d.fell == d.best_drop == 0 and sc.proof(tea, d) is None            # was "نزل 91%"
    # raised and brought back: it costs what it did last week
    dock = _history(db, _prod("noon", "d", "Manhattan USB-C docking converter", 1), (6, 1449), (4, 1255), (3, 2300), (2, 2300), (0, 1255))
    d = analyze(db, dock)
    assert d.fell == d.best_drop == 0 and sc.proof(dock, d) is None
    # 24,999 -> 29,999 -> 23,499 is 6%, not 22%
    tv = _history(db, _prod("btech", "v", "شاشة تلفزيون سامسونج 55 بوصة", 1), (8, 24999), (5, 24999), (4, 29999), (2, 29999), (0, 23499))
    d = analyze(db, tv)
    assert 5.9 < d.fell < 6.1 and d.fell_from == 24999 and "24,999" in sc.why(tv, d)
    # a real one
    dish = _history(db, _prod("vodafone", "b", "غسالة أطباق بوش 13 فرد", 1, category="غسالات"), (8, 29999), (5, 29999), (2, 29999), (0, 22999))
    d = analyze(db, dish)
    assert 23 < d.fell < 24 and sc.proof(dish, d)[1] == "fell"
    # the store's own "before" price proves nothing
    shoe = _history(db, _prod("jumia", "s", "حذاء رياضي", 1), (0, 500))
    shoe.list_price = 2000
    assert sc.proof(shoe, analyze(db, shoe)) is None


def test_hot_deals_shout_and_stay_few():
    from pricebot.deals import analyze
    from pricebot.messages import hot_text
    db, sent = DB(":memory:"), []

    async def notify(chat, p, d, reason):
        sent.append((p, d, reason))
    cfg = Config(); cfg.channel_id = ""
    sc = Scanner(cfg, db, {}, notify)
    db.ensure_user(1)
    dish = _history(db, _prod("vodafone", "b", "غسالة أطباق بوش 13 فرد", 1, category="غسالات"), (8, 29999), (5, 29999), (2, 29999), (0, 22999))
    laptop = _history(db, _prod("xprs", "l", "Lenovo ThinkPad P14s", 1, category="لابتوب وكمبيوتر"), (8, 132000), (5, 132000), (2, 132000), (0, 99990))
    used = _history(db, _prod("btech", "u", "لاب توب استيراد اتش بي", 1, category="لابتوب وكمبيوتر"), (8, 45000), (5, 45000), (2, 45000), (0, 30000))
    small = _history(db, _prod("jumia", "g", "Battlefield 6 PS5", 1, category="ألعاب وبلايستيشن"), (8, 4125), (5, 4125), (2, 4125), (0, 2525))
    vague = _history(db, _prod("noon", "i", "Dell Inspiron 5580", 1, category="لابتوب وكمبيوتر"), (8, 20000), (5, 20000), (2, 20000), (0, 13000))
    assert sc.hot(vague, analyze(db, vague)) is None
    assert sc.hot(used, analyze(db, used)) is None and sc.hot(small, analyze(db, small)) is None

    async def go(*items):
        for p in items:
            await sc.handle(p, analyze(db, p), db.users(), {}, True)
    asyncio.run(go(dish, laptop))
    assert [r.startswith(sc.HOT) for _, _, r in sent][:1] == [True]
    assert sum(r.startswith(sc.HOT) for _, _, r in sent) == 1                  # the next one hours later
    text = hot_text(*sent[0])
    assert "الحق" in text and "<b>23%</b>" in text and "7,000" in text and "22,999" in text and "29,999" in text
    assert "None" not in text and "href=" in text
    # another store sells it for as much: a normal price now, nothing to shout about
    a17 = _history(db, _prod("jumia", "a", "Samsung Galaxy A17 256GB", 1, category="mobiles"), (8, 19964), (5, 19964), (2, 19964), (0, 16698))
    assert sc.hot(a17, analyze(db, a17))
    db.record(_prod("xprs", "a", "Samsung Galaxy A17 256GB", 16699, category="mobiles"))
    assert sc.hot(a17, analyze(db, a17)) is None


def test_deals_of_each_kind_hold_that_kind():
    from pricebot.webexport import is_tile
    assert is_tile("laptop", "لابتوب وكمبيوتر", "Lenovo ThinkPad P14s, 32GB Ram, 512GB SSD", 99990)
    assert not is_tile("laptop", "لابتوب وكمبيوتر", "Kingston 32GB RAM for laptop DDR5 memory", 9000)
    assert not is_tile("tv", "تلفزيونات", "شاشة فيو سونيك جيمينج مقاس 27 بوصه", 7999)
    assert is_tile("tv", "تلفزيونات", "شاشة تلفزيون هاير ، مقاس 32 بوصة ، ليد", 6299)
    assert not is_tile("tablet", "تابلت", "Joyroom Stylus Pen for iPad", 3500)
    db = DB(":memory:")
    _history(db, _prod("xprs", "l", "Lenovo ThinkPad P14s, 32GB Ram", 1, category="لابتوب وكمبيوتر"), (8, 132000), (5, 132000), (2, 132000), (0, 99990))
    _history(db, _prod("noon", "p", "Joyroom Stylus Pen for iPad", 1, category="تابلت"), (8, 5000), (5, 5000), (2, 5000), (0, 3500))
    out = Scanner(Config(), db, {}, None).deals_for_app()
    assert [x["s"] for x in out["laptop"]] == ["xprs"] and out["tablet"] == [] and len(out["all"]) == 2


def test_a_bad_moment_on_the_line_loses_no_answer():
    import httpx
    from pricebot import telegram_request as tr
    pauses, tr.PAUSES = tr.PAUSES, (0, 0)
    seen = []

    def line(*steps):
        steps = list(steps)

        def answer(req):
            seen.append(req.url.path.rsplit("/", 1)[-1])
            step = steps.pop(0)
            if isinstance(step, Exception):
                raise step
            return httpx.Response(200, json={"ok": True, "result": True})
        r = tr.SteadyRequest()
        r._client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        return r

    async def run():
        url = "https://api.telegram.org/bot1:x/"
        code, _ = await line(httpx.ConnectTimeout("x"), httpx.ReadTimeout("x"), 1).do_request(url + "sendMessage", "POST")
        assert code == 200 and seen == ["sendMessage"] * 3
        seen.clear()
        for method, steps, tries in (("sendMessage", [httpx.ConnectError("x")] * 3, 3),      # a real outage: said so
                                     ("sendPhoto", [httpx.ReadTimeout("x"), 1], 1),          # it may still arrive
                                     ("sendPhoto", [httpx.ConnectTimeout("x"), 1], 2)):
            try:
                await line(*steps).do_request(url + method, "POST")
                assert tries == 2
            except Exception as e:
                assert type(e).__module__ == "telegram.error" and tries != 2, repr(e)
            assert len(seen) == tries, (method, seen)
            seen.clear()
    try:
        asyncio.run(run())
    finally:
        tr.PAUSES = pauses


def test_a_question_is_answered_when_the_connection_is_back():
    from types import SimpleNamespace as NS
    from telegram import Chat, Message, Update
    from telegram.error import TimedOut
    from pricebot.bot import PriceBot
    bot = PriceBot.__new__(PriceBot)
    bot.AGAIN = (0, 0, 0)
    asked, down = [], [2]

    async def process(u):                     # the first two answers can't be sent either
        asked.append(u.message.text)
        if down[0]:
            down[0] -= 1
            await bot.on_error(u, NS(error=TimedOut()))
    bot.app = NS(process_update=process)

    def said(i, text):
        return Update(i, message=Message(i, None, Chat(7, "private"), text=text))

    async def run():
        await bot.on_error(said(1, "s26 fe 512"), NS(error=TimedOut()))
        for _ in range(20):
            await asyncio.sleep(0)
        assert asked == ["s26 fe 512"] * 3 and not bot._again and not bot._waiting_answers
        await bot.on_error(said(2, "/watch A57"), NS(error=TimedOut()))           # it was already added
        await bot.on_error(None, NS(error=TimedOut()))
        for _ in range(20):
            await asyncio.sleep(0)
        assert len(asked) == 3
    asyncio.run(run())


def test_a_size_nobody_sells_is_said_not_swapped_for_another_phone():
    from pricebot.bot import PriceBot
    db = DB(":memory:")
    db.record(_prod("orange", "1", "Samsung Galaxy S26 256 GB", 51999, category="mobiles"))
    db.record(_prod("jumia", "2", "Samsung Galaxy S26 12GB 256GB", 46280, category="mobiles"))
    db.record(_prod("alsheikh", "3", "Samsung Galaxy S26 FE 5G 512GB", 44000, category="mobiles"))
    db.record(_prod("alsheikh", "4", "Samsung Galaxy S26 Ultra 512GB", 77000, category="mobiles"))
    bot = PriceBot.__new__(PriceBot); bot.db = db
    db.record(_prod("noon", "0", "Samsung Galaxy S26", 58000, category="mobiles"))              # no size written
    rows = db.search("Samsung Galaxy S26 512")
    assert [r["sku"] for r in rows] == ["2", "1", "0"]                      # was the S26 FE's 44,000 under the S26's name
    shown, note = bot.not_that_one("Samsung Galaxy S26 512", rows)
    assert shown == "Samsung Galaxy S26 256GB" and "512GB" in note and "مش موجودة" in note and "256GB" in note
    for q in ("s26", "s26 256", "s26 fe 512", "s26 ultra"):
        assert bot.not_that_one(q, db.search(q)) == (q, ""), q
    sc = Scanner(Config(), db, {}, None)
    assert sc.keyword_matches("s26 512") == [] and len(sc.keyword_matches("s26 fe 512")) == 1      # watched: told when it comes
    db.record(_prod("vodafone", "5", "Samsung Galaxy S26 512GB", 60999, category="mobiles"))
    assert [r["sku"] for r in db.search("s26 512")] == ["5"] and len(sc.keyword_matches("s26 512")) == 1
    db.record(_prod("noon", "6", "Huawei nova 15 Max 256GB", 18241, category="mobiles"))
    rows = db.search("huawei nova 15")
    assert [r["sku"] for r in rows] == ["6"] and "أقرب حاجة" in bot.not_that_one("huawei nova 15", rows)[1]


def test_ram_sizes_under_one_key():
    import tempfile
    from pricebot import webexport
    from pricebot.verify import ram_gb, other_stores
    assert ram_gb("Samsung Galaxy A57 5G 8/256GB") == 8 and ram_gb("Infinix هوت 70، ذاكرة 4 جيجابايت") == 4
    assert ram_gb("هونر X7e – 128 GB, 6 GB, أزرق") == 6 and ram_gb("iPhone 17 256GB") is None
    with tempfile.TemporaryDirectory() as tmp:
        db = DB(os.path.join(tmp, "t.db"))
        now = time.time()
        db.record(_prod("jumia", "h4", "Infinix Hot 70 4/128 GB", 10555, category="mobiles"), now - 60)
        db.record(_prod("twob", "h6", "Infinix Hot 70 6/128 GB", 11999, category="mobiles"), now - 60)
        db.record(_prod("raya", "h", "Infinix Hot 70 128 GB", 12500, category="mobiles"), now - 60)
        key = db.product("jumia:h4")["model_key"]
        assert {s for s, _, _ in other_stores(db, "jumia", key, ram=4)} == {"raya"}     # not the 6 GB one
        m = webexport.build(db, now)["models"][0]
        rams = {o["s"]: o.get("r") for o in m["o"]}
        assert rams == {"jumia": 4, "twob": 6, "raya": None} and "4/128" not in m["t"] and "6/128" not in m["t"]
        db.con.close()


def test_model_key_brand_number_phones():
    from pricebot.verify import model_key as k
    assert k("honor", "\u200f\u2066هونر\u2069 \u2066600\u2069 \u20665G\u2069 بشرحتين - 12 جيجابايت / 256 جيجابايت") == "honor|honor6005g|256"
    assert k("honor", "Honor هاتف  600 5G ثنائي الشريحة، سعة تخزين 256 جيجابايت") == k("honor", "Honor 600 12/256") == "honor|honor6005g|256"
    assert k("xiaomi", "شاومى 17T - رامات 12 جيجا - 256 جيجا بايت") == k("xiaomi", "Xiaomi 17T 5G 12/256") == "xiaomi|xiaomi17t5g|256"
    assert k("realme", "ريلمي هاتف ذكي 16 5G ثنائي شرائح الاتصال 256GB") == "realme|realme165g|256"
    assert k("honor", "اونر 400 لايت 8GB RAM، تخزين 256GB 5G") == "honor|honor400lite5g|256"
    assert k("apple", "Apple آي فون 17 برو ماكس، 256 جيجابايت") == "apple|iphone17promax|256"
    assert k("samsung", "موبايل سامسونج جالكسي زد فولد 8 وذاكرة 256 جيجا") == k("samsung", "Samsung Galaxy Z Fold8 256GB")
    assert k("infinix", "Infinix إنفينيكس جي تي 30 برو، سعة تخزين 512 جيجابايت") == k("infinix", "Infinix GT 30 Pro 5G 12/512")
    assert k(None, "انفنيكس نوت ايدج بشريحتين اتصال، 256 جيجابايت") == k("infinix", "Infinix NOTE Edge 5G 8/256 GB")
    # a gift named after the model code is not the phone: "بوكو X8 برو (هدية ساعة شاومي 5)"
    assert k(None, "موبايل سمارت 20 تيتانيوم، رام 4GB وتخزين 64GB") == "infinix|smart20|64"     # Smart = Infinix
    assert k(None, "موبايل رينو 15 اف شبكة الجيل الخامس 5G بسعة 12 جيجابايت + 256 جيجابايت") == "oppo|reno15f5g|256"
    assert k("samsung", "سامسونج جوال جالكسي اس 25 اف اي 256 جيجا") == "samsung|s25fe|256"
    assert k("xiaomi", "بوكو X8 برو 5G (مع هديه مجانيه ساعه شاومي 5 اكتف) - 12 جيجا بايت / 512 جيجا بايت") == "xiaomi|x8pro5g|512"


def test_pc_parts_are_computers():
    from pricebot.catalog import section_for
    for t in ("ايه ام دي رايزن 7 5700X معالج", "Apacer RAM 16GB DDR5 5600MHz", "Seagate Exos X18 18TB Internal Hard Drive",
              "باور سبلاي 8.5 امبير 100 وات", "Kingston DataTraveler Exodia 64GB", "MSI PRO B860M-E DDR5 Motherboard"):
        assert section_for(t) == "لابتوب وكمبيوتر", t
    assert section_for("ساتر رضاعه قطن معالج بيكرف") != "لابتوب وكمبيوتر"


def test_price_text_names_ram_when_stores_differ():
    from pricebot.messages import price_text
    row = lambda st, t, p: {"store": st, "title": t, "last_price": p, "url": "u", "model_key": "infinix|hot70|128",
                            "key": st + ":1", "tax": None, "coupon_price": None, "last_seen": time.time(),
                            "last_list_price": None}
    st = {"min": 9299, "avg": 10700, "max": 12100, "n": 2}
    text = price_text("هوت 70", [row("jumia", "Infinix Hot 70 4/128 GB", 9299),
                                 row("amazon", "Infinix Hot 70 6/128 GB", 12100)], st, st)
    assert "· رام 4" in text and "· رام 6" in text
    same = price_text("هوت 70", [row("jumia", "Infinix Hot 70 4/128 GB", 9299),
                                 row("amazon", "Infinix Hot 70 4/128 GB", 9999)], st, st)
    assert "رام 4" not in same


def test_jumia_sold_out_redirect():
    import asyncio
    from pricebot.stores.jumia import Jumia
    j = Jumia.__new__(Jumia)
    async def get(url, extra_headers=None):
        j.last_url = "https://www.jumia.com.eg/ar/android-phones/?oos=1"
        return "<html>a category page</html>"
    j._get = get
    p = asyncio.run(j.fetch("https://www.jumia.com.eg/ar/xiaomi-redmi-note-15-5g-256gb8gb-purple-134147172.html"))
    assert p is not None and not p.in_stock and p.sku == "134147172" and p.store == "jumia"


def test_amazon_page_without_a_buy_box_is_sold_out():
    from pricebot.stores.amazon import Amazon
    a = Amazon.__new__(Amazon)
    page = open("D:/pricebot_lab/amz_oos.html", encoding="utf-8").read() if os.path.exists("D:/pricebot_lab/amz_oos.html") \
        else '<span id="productTitle">Samsung Galaxy A57</span><a id="buybox-see-all-buying-choices">شاهد كل خيارات الشراء</a>'
    p = a.parse_product(page, "B0FLDZHTYG")
    assert p is not None and not p.in_stock and p.sku == "B0FLDZHTYG"
    assert a.parse_product("<html><form action='/errors/validateCaptcha'></form></html>", "B0X") is None   # captcha: unknown
    ok = a.parse_product('<span id="productTitle">Galaxy A57</span><span class="priceToPay"><span class="a-offscreen">'
                         '29,000 جنيه</span></span><input id="add-to-cart-button">', "B0Y")
    assert ok.in_stock and ok.price == 29000


def test_clean_model_names():
    from pricebot.webexport import display_name as n
    assert n("oppo|reno16f5g|256", []) == "Oppo Reno 16F 5G 256GB"
    assert n("samsung|s26fe|256", []) == "Samsung Galaxy S26 FE 256GB"
    assert n("samsung|fold8ultra|1024", []) == "Samsung Galaxy Z Fold 8 Ultra 1TB"
    assert n("apple|iphone17promax|256", []) == "iPhone 17 Pro Max 256GB"
    assert n("honor|x7eplus5g|128", []) == "Honor X7e Plus 5G 128GB"
    assert n("honor|honor6005g|256", []) == "Honor 600 5G 256GB"
    assert n("xiaomi|redminote15proplus5g|256", []) == "Redmi Note 15 Pro+ 5G 256GB"
    assert n("xiaomi|c85|256", ["بوكو C85 – اسود, 8 GB, 256 GB"]) == "Poco C85 256GB"
    assert n("xiaomi|xiaomi17t5g|512", []) == "Xiaomi 17T 5G 512GB"
    assert n("infinix|hot60i|128", []) == "Infinix Hot 60i 128GB"
    assert n("sary|s101|32", []) is None                                   # unknown brand: the store's title


def test_tablets_filed_with_phones():
    from pricebot.catalog import is_tablet_title
    assert is_tablet_title("جهاز لوحي سامسونج جالاكسي تاب S10 FE بلس، أندرويد 5G")
    assert is_tablet_title("شاومي ريدمي باد 2 واي فاي فقط") and is_tablet_title("Lenovo Tab One 4G - 4GB RAM - 128GB")
    assert not is_tablet_title("هارد ديسك خارجي من هيك فيجن 512 جيجابايت متوافق مع لابتوب وجهاز لوحي")
    assert not is_tablet_title("Samsung Galaxy S26 FE 256GB") and not is_tablet_title("لابتوب لينوفو")
    db = DB(":memory:")
    db.record(_prod("amazon", "t1", "سامسونج جالاكسي تاب S10 FE 5G 128GB", 40642, category="mobiles"))
    row = db.product("amazon:t1")
    assert row["category"] == "تابلت" and not (row["model_key"] or "").startswith("samsung|s10fe")
    db.record(_prod("amazon", "t2", "Samsung Galaxy Tab S10 FE 5G 128GB", 40642, category="تابلت"))
    assert db.product("amazon:t2")["category"] == "تابلت"                    # never pulled back to phones


def test_xprs_feed():
    import json
    from pricebot.stores.xprs import Xprs
    from pricebot.db import ALL_STORES
    feed = {"products": [{"title": "Samsung Galaxy A08 Dual Sim 4G 6GB Ram 128GB", "handle": "samsung-galaxy-a08",
                          "product_type": "mobile Phones", "vendor": "Samsung", "tags": [], "images": [],
                          "variants": [{"id": 1, "title": "Silver", "price": "13425.00", "compare_at_price": None,
                                        "available": True}]}]}
    ps = Xprs.__new__(Xprs).parse_feed(json.dumps(feed), phone_hint=True)
    assert len(ps) == 1 and ps[0].store == "xprs" and ps[0].price == 13425 and ps[0].category == "mobiles"
    assert "myxprs.com/products/samsung-galaxy-a08" in ps[0].url and "xprs" in ALL_STORES.split(",")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:            # had every store on: the new one is switched on too
        path = os.path.join(tmp, "t.db")
        db = DB(path)
        db.ensure_user(7)
        db.con.execute("UPDATE users SET stores=? WHERE chat_id=7",
                       ("amazon,jumia,noon,btech,dream2000,vodafone,alsheikh,mobilaty,twob,orange,raya,tradeline,kimo",))
        db.con.commit(); db.con.close()
        db = DB(path)
        assert "xprs" in db.ensure_user(7)["stores"].split(",")
        db.con.close()


def test_previous_model():
    from pricebot.verify import previous_model
    assert previous_model("samsung|s26fe|256") == "samsung|s25fe|256"
    assert previous_model("apple|iphone18promax|512") == "apple|iphone17promax|512"
    assert previous_model("samsung|a57|256|5g") == "samsung|a56|256|5g"
    assert previous_model("honor|x7e|128") is None and previous_model("vivo|y21|128") is None
    assert previous_model("samsung|zfold8|512") is None or previous_model("samsung|zfold8|512") == "samsung|zfold7|512"
    assert previous_model("apple|iphone1|64") is None and previous_model("") is None
    from pricebot.verify import next_model
    assert next_model("samsung|s25fe|256") == "samsung|s26fe|256" and next_model("honor|x7e|128") is None


def test_model_watch_target():
    db = DB(":memory:")
    db.record(_prod("jumia", "2", "Samsung Galaxy A17 128GB", 10000, category="mobiles"))
    mk = db.con.execute("SELECT model_key FROM products WHERE key='jumia:2'").fetchone()[0]
    db.ensure_user(5)
    db.add_model_watch(5, mk, "Galaxy A17", 10000)
    db.meta_set(f"mtgt:5:{mk}", "1700000000:9000")          # "🎯 لو نزل 10%"
    sc = Scanner(Config(), db, {}, None)
    got = []
    async def notify(chat, w, row, back=False):
        got.append(row["last_price"])
    sc.model_notify = notify
    db.record(_prod("jumia", "2", "Samsung Galaxy A17 128GB", 9500, category="mobiles"))
    assert asyncio.run(sc.scan_model_watches()) == 0 and db.model_watches(5)[0]["best"] == 10000   # 5% down: quiet
    db.record(_prod("jumia", "2", "Samsung Galaxy A17 128GB", 8900, category="mobiles"))
    assert asyncio.run(sc.scan_model_watches()) == 1 and got == [8900]                           # target reached
    assert db.meta_get(f"mtgt:5:{mk}").endswith(":")                                             # cleared
    db.record(_prod("jumia", "2", "Samsung Galaxy A17 128GB", 8700, category="mobiles"))
    assert asyncio.run(sc.scan_model_watches()) == 1                                             # every new low again


def test_upgrade_pairs():
    from pricebot.webexport import upgrade_pairs
    from pricebot.messages import upgrade_text
    o = lambda p: [{"s": "jumia", "p": p, "u": "https://x/" + str(p)}]
    ms = [{"k": "samsung|s25fe|256", "t": "Galaxy S25 FE 256GB", "o": o(39000)},
          {"k": "samsung|s26fe|256", "t": "Galaxy S26 FE 256GB", "o": o(38999)},
          {"k": "samsung|a17|128", "t": "Galaxy A17 128GB", "o": o(10000)},
          {"k": "samsung|a18|128", "t": "Galaxy A18 128GB", "o": o(13000)},          # 30% more: not listed
          {"k": "honor|x6e|128", "t": "Honor X6e", "o": o(10000)},
          {"k": "honor|x7e|128", "t": "Honor X7e", "o": o(9000)}]                   # a tier, not a year
    ps = upgrade_pairs(ms)
    assert [(p["old"], p["new"]) for p in ps] == [("Galaxy S25 FE 256GB", "Galaxy S26 FE 256GB")]
    assert "S26 FE" in upgrade_text(ps) and "أرخص بـ 1" in upgrade_text(ps)
    assert "مفيش" in upgrade_text([])


def test_vivobook_is_asus():
    from pricebot.catalog import normalize_brand
    assert normalize_brand("vivo", "لابتوب ASUS Vivobook 15 X1504AA-BQNF857W") == "asus"
    assert normalize_brand("فيفو بوك", "لاب توب اسوس فيفو بوك 15 - X1504VA-BL823W") == "asus"
    assert normalize_brand(None, "لابتوب فيفيفوك 15 X1504MA-BQL855W") == "asus"
    assert normalize_brand("vivo", "Vivo Y21 5G, 4GB Ram, 128GB") == "vivo"
    assert normalize_brand(None, "فيفو V50 لايت") == "vivo"


def test_shopify_links_answered_from_feed():
    from pricebot.stores.kimo import Kimo
    db = DB(":memory:")
    db.record(_prod("kimo", "4455", "Samsung Galaxy A17 128GB - Black", 12000, category="mobiles"))
    db.con.execute("UPDATE products SET url='https://www.kimostore.net/products/galaxy-a17?variant=4455' WHERE key='kimo:4455'")
    db.con.commit()
    k = Kimo(None, "test")
    async def no_page(url):
        raise AssertionError("a Shopify product page was opened")
    k.fetch = no_page
    sc = Scanner(Config(), db, {"kimo": k}, None)
    p, d = asyncio.run(sc.check_product("https://www.kimostore.net/products/galaxy-a17?variant=4455"))
    assert p is not None and p.price == 12000 and p.key == "kimo:4455" and p.in_stock
    p, _ = asyncio.run(sc.check_product("https://www.kimostore.net/products/galaxy-a17"))   # no variant: by handle
    assert p is not None and p.key == "kimo:4455"
    p, d = asyncio.run(sc.check_product("https://www.kimostore.net/products/not-in-feed"))
    assert p is None and d is None


def test_watch_from_app_with_target():
    from pricebot.bot import PriceBot
    db = DB(":memory:")
    db.record(_prod("jumia", "2", "Samsung Galaxy A17 128GB", 10000, category="mobiles"))
    mk = db.con.execute("SELECT model_key FROM products WHERE key='jumia:2'").fetchone()[0]
    db.ensure_user(5)
    sent = []
    class FakeBot:
        async def send_message(self, chat, text, **kw):
            sent.append(text)
    class FakeApp:
        bot = FakeBot()
    b = PriceBot.__new__(PriceBot); b.db = db; b.app = FakeApp()
    asyncio.run(b.watch_model(5, db.model_id(mk), 10))
    assert db.model_watches(5) and db.meta_get(f"mtgt:5:{mk}").endswith(":9000")
    assert "9,000" in sent[-1] and "10%" in sent[-1]


def test_stores_word():
    from pricebot.messages import stores_word
    assert [stores_word(n) for n in (1, 2, 3, 10, 11, 14)] == ["متجر واحد", "متجرين", "3 متاجر", "10 متاجر", "11 متجر", "14 متجر"]


def test_direct_store_links():
    from pricebot.links import direct_url, is_made_link
    pz = "https://eg.pricena.com/en/product/elvive-oil-price-in-egypt-38044879"
    assert direct_url("amazon", pz, "L'OREAL Elvive Oil 100ml B0CZ38KQQH") == "https://www.amazon.eg/dp/B0CZ38KQQH"
    assert direct_url("amazon", pz, "Samsung Galaxy A57 - 8GB").startswith("https://www.amazon.eg/s?k=Samsung+Galaxy+A57")
    assert direct_url("noon", pz, "Samsung Galaxy S26").startswith("https://www.noon.com/egypt-ar/search/?q=Samsung")
    assert direct_url("jumia", "https://www.jumia.com.eg/x.html", "t") == "https://www.jumia.com.eg/x.html"
    assert is_made_link("https://www.noon.com/egypt-ar/search/?q=a") and not is_made_link("https://www.amazon.eg/dp/B0CZ38KQQH")
    from pricebot.stores.amazon import Amazon
    from pricebot.stores.base import Product
    a = Amazon.__new__(Amazon); a.tag = ""
    p = Product(store="amazon", sku="pz-38044879", title="x", price=453, url="https://www.amazon.eg/dp/B0CZ38KQQH")
    assert a.affiliate_url(p) == "https://www.amazon.eg/dp/B0CZ38KQQH"


def test_offer_question():
    from pricebot.query import parse_offer
    from pricebot.messages import offer_text
    assert parse_offer("S26 بـ 45000 كويس؟") == (45000.0, "S26")
    assert parse_offer("المحل عارض عليا A57 ب 17 الف") == (17000.0, "A57")
    assert parse_offer("S26 256GB 45,000 جنيه مناسب؟") == (45000.0, "S26 256GB")
    assert parse_offer("A57 كويس؟") is None and parse_offer("S26 45000") is None
    assert parse_offer("سامسونج تحت 15000") is None
    assert "لقطة" in offer_text("S26", 40000, 41000, "Jumia", 9, None)
    assert "سعر كويس" in offer_text("S26", 42000, 41000, "Jumia", 9, None)
    t = offer_text("S26", 50000, 41000, "Jumia", 9, 39000)
    assert "غالي" in t and "يمكن ينزل" in t and "39,000" in t
    assert "اتأكد قبل ما تدفع" in offer_text("S26", 20000, 41000, "Jumia", 9, None)


def test_deal_text_is_short():
    from pricebot.deals import DealInfo
    db = DB(":memory:")
    p = _prod("amazon", "pz-1", "Elvive Oil 100ml", 453, category="عناية شخصية")
    db.record(p)
    d = analyze(db, p)
    d.others = [("noon", 823, None)]; d.vs_others = 45
    text = deal_text(p, d, reason="🏷️ أرخص من باقي المتاجر بـ 45% (عناية شخصية)")
    assert text.count("45%") == 1 and "الضريبة" not in text and "💰 <b>453" in text
    assert len(text.split("\n")) <= 6


def test_egyptian_counting():
    from pricebot.words import count, ago
    assert [count(n, "d") for n in (1, 2, 5, 11)] == ["يوم", "يومين", "5 أيام", "11 يوم"]
    assert [ago(s) for s in (30, 120, 540, 7200, 36000, 172800)] == ["دقيقة", "دقيقتين", "9 دقايق", "ساعتين", "10 ساعات", "يومين"]


def test_help_is_short():
    from pricebot.messages import HELP, HELP_ALL
    from pricebot.stores import STORE_LABELS
    assert len(HELP.split("\n")) <= 12 and "/watch" in HELP and "كويس؟" in HELP
    assert f"{len(STORE_LABELS)} متجر" in HELP                 # the count stays true when a store is added
    assert "/taqseet" in HELP_ALL and "XPRS" in HELP_ALL


def test_arabic_name_under_english_titles():
    from pricebot.arname import arabic_name as a
    from pricebot.messages import deal_text
    from pricebot.stores import Product
    from pricebot.deals import DealInfo
    assert a("Philips MG5730 Series 5000 Multigroom") == "ماكينة حلاقة وتشذيب"
    assert a("Logitech K120 Wired Keyboard") == "كيبورد"
    assert a("Tefal Easy Fry Air Fryer 4.2L") == "قلاية هوائية"
    assert a("HP 15 Laptop 16GB RAM 512GB SSD") == "لابتوب"                 # spec words don't win
    assert a("Anti-Vibration Washing Machine Feet Pads - Set of 4") != "غسالة"  # pads FOR a washer
    assert a("Spigen Rugged Armor case for Galaxy S26") == "جراب / كفر"
    assert a("Sony DualSense Wireless Controller For PS5") == "دراعة ألعاب"
    assert a("ثلاجة توشيبا 338 لتر") is None                               # already Arabic
    assert a("Samsung Galaxy A57 5G", "mobiles") is None                   # everybody knows a phone
    assert a("Kieslect Chooper") is None and a("") is None and a(None) is None
    p = Product("jumia", "x1", "Logitech K120 Wired Keyboard", 450.0, "https://www.jumia.com.eg/x1.html")
    d = DealInfo(price=450.0, avg30=600.0, min30=450.0, max30=600.0, prev=600.0, all_time_low=450.0, points=10, drop_vs_prev=25.0)
    assert deal_text(p, d).split("\n")[1] == "↳ <i>كيبورد</i>"


def test_small_talk_and_question_words():
    from pricebot.query import small_talk, strip_question, names_something
    assert [small_talk(x) for x in ("اهلا", "السلام عليكم", "شكرا يا باشا", "مساعدة", "A57", "اهلي")] == \
        ["hi", "hi", "thanks", "help", None, None]
    assert strip_question("بكام A57؟") == "A57" and strip_question("عايز اعرف سعر S26 لو سمحت") == "S26"
    assert strip_question("بكام") == "" and strip_question("كاميرا كانون") == "كاميرا كانون"   # not inside words
    assert [names_something(x) for x in ("A57", "ps5", "ثلاجة", "-1", "١٢٣", "x", "...")] == \
        [True, True, True, False, False, False, False]


def test_offer_far_from_online_is_another_product():
    from pricebot.messages import offer_text
    t = offer_text("زيت جير 75w-90", 5000, 290, "Jumia", 1, None, phone=False)
    assert "منتج تاني" in t and "الرام" not in t
    assert "الرام" not in offer_text("قلاية هوائية", 2100, 2000, "Jumia", 2, None, phone=False)
    assert "الرام" in offer_text("Galaxy A57", 17500, 17000, "Raya", 5, None)


def test_type_search_finds_the_thing_not_its_accessories():
    from pricebot.arname import is_main_item as m
    assert m("مجموعة ادوات تنظيف الاكترونيات لاجهزة (اللاب توب - سماعة الاذن - الكيبورد", "كيبورد") is False
    assert m("كيبورد لاسلكي لوجيتك K230", "كيبورد") and m("Logitech K120 Wired Keyboard", "كيبورد")
    assert m("Rapoo Keyboard Cleaning Kit", "كيبورد") is False
    assert m("حقيبة لحفظ جهاز البلايستيشن 5", "بلايستيشن") is False
    assert m("انكر جراب ايفون 15 برو ماكس", "ايفون") is False and m("ابل ايفون 17 برو ماكس", "ايفون")
    assert m("Stackable Food Fridge Organizers with Cutout Handles", "ثلاجة") is False
    assert m("شاشة LCD بديلة لأجهزة Huawei mate 10", "شاشة") is False
    assert m("طقم مكنسة بلاستيكية على شكل بطة للأطفال", "مكنسة") is False
    assert m("جراب ايفون 15", "جراب")                              # asking for the accessory itself
    assert m("ريموت لتلفزيون توشيبا", "توشيبا") is None              # brands and models are left alone
    assert m("جراب A57", "A57") is None and m("ثلاجة توشيبا 338", "ثلاجة توشيبا 18 قدم") is None
    db = DB(":memory:")
    for sku, t, pr in (("k1", "مجموعة تنظيف لوحة المفاتيح - منظف كيبورد 11 في 1", 150),
                       ("k2", "كيبورد سلكي ميني للمكتب", 250), ("k3", "كيبورد لاسلكي بلوتوث", 300),
                       ("k4", "Logitech K120 Wired Keyboard", 350), ("k5", "كيبورد جيمنج مضيء", 400)):
        db.record(_prod("jumia", sku, t, pr))
    found = [r["sku"] for r in db.search("كيبورد")]
    assert found == ["k2", "k3", "k4", "k5"]                 # the English one too, not the cleaning kit


def test_alerts_are_paced_one_at_a_time():
    import asyncio, types, time as _t
    from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb
    from telegram.error import Forbidden
    from pricebot.bot import PriceBot
    db = DB(":memory:")
    sent = []

    class FakeBot:
        async def send_message(self, chat, text, **kw):
            if chat == 666:
                raise Forbidden("blocked")
            sent.append((chat, text, kw.get("reply_markup")))

        async def send_photo(self, chat, photo, caption=None, **kw):
            raise RuntimeError("bad image")                 # falls back to text

    def make():
        b = types.SimpleNamespace(db=db, app=types.SimpleNamespace(bot=FakeBot()), PACE=PriceBot.PACE)
        for name in ("deliver", "_send_now", "drain_outbox"):
            setattr(b, name, types.MethodType(getattr(PriceBot, name), b))
        return b

    async def run():
        b = make()
        kb = Kb([[Btn("🛒 افتح", url="https://example.com/x")]])
        for n in range(5):
            await b.deliver(111, f"deal {n}", kb, photo="https://img/x.jpg")
        await b.deliver(222, "other chat", None)
        assert [x[1] for x in sent] == ["deal 0", "other chat"]      # one each, right away
        assert db.outbox_count(111) == 4
        assert await b.drain_outbox() == 0                         # too soon: still waiting
        gap = b._next_alert_at["111"] - _t.time()
        assert 55 <= gap <= 120
        assert sent[0][2].inline_keyboard[0][0].url == "https://example.com/x"
        b2 = make()                                                 # a restart: the queue is still there
        assert await b2.drain_outbox() == 1 and sent[-1][1] == "deal 1"
        assert sent[-1][2].inline_keyboard[0][0].text == "🛒 افتح"   # buttons survive the database
        await b2.deliver(666, "to someone who blocked the bot")
        await b2.deliver(666, "again")
        b2._next_alert_at["666"] = 0
        await b2.drain_outbox()
        assert db.outbox_count(666) == 0
        await b2.deliver(333, "now", paced=False)                   # an answer: not queued
        assert sent[-1][1] == "now" and db.outbox_count(333) == 0
        for n in range(30):
            db.outbox_add(444, f"x{n}")
        assert db.outbox_count(444) == db.OUTBOX_CAP                # a flood is cut
        db.outbox_add(555, "old", now=int(_t.time()) - 7 * 3600)
        assert "555" not in db.outbox_chats()                       # a 7-hour-old price is not news
    asyncio.run(run())


def test_strongest_alert_goes_first():
    db = DB(":memory:")
    db.outbox_add(1, "drop 5%", prio=5)
    db.outbox_add(1, "drop 40%", prio=40)
    db.outbox_add(1, "your watch", prio=db.PRIO_ASKED)
    db.outbox_add(1, "drop 40% later", prio=40)
    assert [db.outbox_pop(1)["text"] for _ in range(4)] == ["your watch", "drop 40%", "drop 40% later", "drop 5%"]
    for n in range(db.OUTBOX_CAP):
        db.outbox_add(2, f"weak {n}", prio=3)
    assert db.outbox_add(2, "strong", prio=35)                  # a full queue drops its weakest for a stronger one
    assert not db.outbox_add(2, "weaker still", prio=1)
    assert db.outbox_count(2) == db.OUTBOX_CAP and db.outbox_pop(2)["text"] == "strong"


def test_arabic_names_checked_by_hand():
    from pricebot.arname import arabic_name as a
    from pricebot.catalog import section_for
    cases = {
        "KIMBO AROMA INTENSO 250 GM - Bag, g Pack of 1 B00J5MZSAQ": "قهوة",          # the bag is the packaging
        "AquaFlask New Sports Water Bottle, 0.65L, Vacuum Insulated": "زجاجة / قزازة",
        "Mark Ryden MR-5045 Black Travel Duffel Bag for Men 30L": "شنطة جيم / رياضة",
        "Xiaomi Pad 7": "تابلت", "Redmi Pad 2 Pro 5G - 256GB - 8GB RAM - Gravity Grey": "تابلت",
        "Braun All-in-One Series XT5, +6 Styling Tools, 4D Flex Blade": "ماكينة حلاقة وتشذيب",
        "DELL Pro Tower Pc With Core i5-14500 Processor 8GB RAM": "كمبيوتر مكتبي",
        "Belt Hanger, Tank Top Bra Hangers, 8-Hook Tie Rack": "شماعة",
        "Decathlon Kids Football Gloves - F100 - Grip - Red/Blue": "جوانتي",
        "Sleeping Dogs for PS4": "لعبة فيديو", "Grand Theft Auto V - Action & Shooter - PlayStation 4 PS4": "لعبة فيديو",
        "Dual Shock 4 for PS4": "دراعة ألعاب", "Sony Original Game Pad DualSense PlayStation 5 - Cosmic Red": "دراعة ألعاب",
        "Sony PlayStation 5 Console Slim": "جهاز ألعاب",
        "500 PCS Upholstery Carpet Tacks Bulk, 4x13mm Black Furniture Nails": "مسامير",
        "TopGyro X Kelberos Flame WS-B0WB Beyblade-Style Spinning Top": "بلبل (لعبة)",
        "Atum Trendy Ruffle Orange Bikini": "مايوه", "Keep Smiling Mono Zero Pencil Eraser, Model 1001": "أستيكة",
        "My Way - Perfume, Soul, Eau De Parfum For Men, 50ML": "برفان",
        "Creatine Gummies - 3000mg Creatine Monohydrate per Serving": "مكمل غذائي",
        "LC Waikiki Striped Detail Bustier with Removable Pads": "ملابس داخلية",
        "Ugreen 10170 HDMI Monitor Cable 10m - Black": None,                      # (cable vs monitor: either is fine)
    }
    cases.update({                                   # second hand check
        "Xigmatek Heaven ARGB Gaming Mid Tower Case": "كيسة كمبيوتر",
        "ELTERAZONE Universal Samsung Tv Remote All Led Qled": "ريموت",
        "Mienta - Stand Fan 18\" With Remote Control NeoAir": "مروحة",
        "LG 65 inch OLED AI B5 4K 120Hz Smart TV Magic Remote WebOS25": "تلفزيون",
        "Lutz Marx Bathub Mixer Chrome - E11032104": "خلاط / حنفية مية",
        "TP-LINK 8 Port Fast Ethernet 10 100Mbps PoE Switch 4 Ports 57W Desktop Plug & Play": "سويتش شبكة",
        "Hp MONITOR S5 527DA 27\" FHD Display Dual speaker + Height adjustable": "شاشة كمبيوتر",
        "Cantu Care For Kids Nourishing Conditioner - 237 Ml": "بلسم",
        "Arda Ruler Scale 30 cm": "مسطرة", "Scenti Slim Short Diffuser - Black": "معطر جو / فواحة",
        "HQ Laptop Power Cable 1.8m - Black": "سلك / كابل", "EPSON EcoTank Pigment Ink Bottle 110 Black": "حبر طابعة",
        "Dell Inspiron 7490": "لابتوب", "HP Desktop PC 290 G9": "كمبيوتر مكتبي",
        "Funko Pop Games: LOL - Viego League of Legends Collectible Vinyl Figure Gift for Fans": "مجسم / فيجر",
        "Dell Pro KM5221W - Keyboard and Mouse Set Wireless QWERTY UK Black for Latitude": "كيبورد وماوس",
    })
    cases.update({                                   # "شنطة / محفظة" said nothing: which bag, and things that aren't bags
        "FANDARE Laptop Backpack Unisex Business Backpack with USB Port Backpack School Travel Work Bag": "شنطة لابتوب",
        "Hello Baby Diaper Bag, Coral": "شنطة مستلزمات البيبي", "ADIDAS MINECRAFT KIDS BACKPACK": "شنطة مدرسة / أطفال",
        "Chantria CB00621 Stylish Mini Backpack for Women, Small Casual Daypack, Lightweight Travel Shoulder Bag, Cute Fashion Girls": "شنطة ضهر",
        "AHA Space Capsule Pet Carrier Backpack BLUE": "شنطة لنقل القطط والحيوانات",
        "CUBS Pink Mermaid Letter E Pre-School Lunch Bag 6L": "شنطة أكل (لانش بوكس)",
        "Wiwu Hali Sling Crossbody Bag Mini Size": "شنطة إيد / كتف", "Apple iPhone Leather Wallet with MagSafe": "محفظة",
        "Generic 22\" Pany Skateboard PU Flash Wheels Fish Shape With Carry Bag & Tool": "سكيت بورد",
        "Master Lock 4680DBLK TSA Accepted Luggage Lock, Black": "قفل شنطة سفر",
        "Ahmed Tea Ahmad-Tea Mint-Flavored Green Tea Bags, pack of 100 bags": "شاي",
        "Asus ROG Strix G16 G615LP-TS161W ( Ultra 9 290HX Plus, 16GB Ram, with Backpack )": "لابتوب",
        "Sokany Digital Hair Straightener 15023-SK Ceramic Plates and Control": "مكواة فرد شعر",
        "ADIDAS ADIDAS,FIFA World Cup 26 Trionda Club Ball": "كورة", "AHA Stainless Steel Dog Food Bowl (30cm)": "طبق أكل للحيوانات",
        "Siag Bukra Bedroom Door Handle": "أكرة / مقبض باب", "AGM Dining Table Set 4-Piece Dining Room Table with 2 Chairs Bench": "ترابيزة سفرة",
        "Generic Mini foldable ironing table": "ترابيزة مكوة", "BLACK+DECKER Cordless Wet Dry Vacuum Cleaner and Mop": "مكنسة كهربا",
    })
    for title, want in cases.items():
        if want:
            assert a(title) == want, (title, a(title))
    assert section_for("KIMBO AROMA INTENSO 250 GM - Bag, g Pack of 1") != "ملابس وأحذية"
    assert section_for("Mark Ryden Black Travel Duffel Bag for Men 30L") == "ملابس وأحذية"


def test_alert_headline_is_plain():
    db = DB(":memory:")
    sc = Scanner(Config(), db, {}, None)
    p = _prod("jumia", "k1", "ثلاجة شارب 16 قدم نوفروست", 12000, category="ثلاجات وديب فريزر")
    db.record(p)
    d = analyze(db, p)
    d.others, d.vs_others, d.others_from_listing = [("noon", 21000, None), ("raya", 22000, None)], 43, False
    r = sc.reason_other(p, d, 10)
    assert r == "🏷️ أرخص من باقي المتاجر بـ <b>43%</b>" and "ثلاجات" not in r     # the % up front, in bold
    text = deal_text(p, d, r)
    assert "أقرب سعر ليه: Noon" in text and "هتوفر <b>9,000 ج.م</b>" in text and text.count("أرخص") == 1
    d.others = d.others[:1]
    assert sc.reason_other(p, d, 10) is None                                     # one other store can be the odd one


def test_db_copy_never_hangs():
    import tempfile, sqlite3, time as _t
    from pricebot import sync
    d = tempfile.mkdtemp(dir=os.environ.get("TEMP"))
    db = DB(os.path.join(d, "x.db"))
    db.record(_prod("jumia", "s1", "Thing", 100))
    db.con.commit()
    snap, _ = sync.snapshot(db)
    assert os.path.dirname(snap) == os.path.join(d, "tmp")              # next to the db, not on C:
    assert sqlite3.connect(snap).execute("SELECT COUNT(*) FROM products").fetchone()[0] == 1
    other = sqlite3.connect(os.path.join(d, "x.db"), timeout=0)
    other.execute("BEGIN EXCLUSIVE")                                   # another process locks the file
    t0 = _t.monotonic()
    try:
        sync.snapshot(DB(os.path.join(d, "x.db")), limit=1)
        assert False, "copied a locked database?"
    except (TimeoutError, sqlite3.OperationalError):
        pass
    assert _t.monotonic() - t0 < 25                                    # gave up instead of waiting forever (8 s, more on a busy laptop)
    other.rollback()
    assert len(os.listdir(os.path.join(d, "tmp"))) == 1                # the failed copy was removed
    import inspect
    from pricebot.bot import PriceBot
    assert "to_thread(sync.snapshot" in inspect.getsource(PriceBot.sync_job)


def test_watchdog_restarts_a_frozen_bot():
    import asyncio, time as _t
    from pricebot.watchdog import Watchdog, keep_beating
    fired = []
    dog = Watchdog(limit=1.0, check=0.1, on_freeze=lambda: fired.append(1)).start()

    async def healthy_then_frozen():
        beats = asyncio.create_task(keep_beating(dog, every=0.1))
        await asyncio.sleep(2.0)                    # beating: nothing happens
        assert not fired
        _t.sleep(2.0)                               # the loop stands still, like the blocked database copy
        beats.cancel()
    asyncio.run(healthy_then_frozen())
    assert fired == [1] and dog.fired
    dog2 = Watchdog(limit=1.0, check=0.1, on_freeze=lambda: fired.append(2))
    dog2.last -= 50                                 # the laptop slept 50 s: the checker sees a big gap first
    dog2._watch_once = None
    import threading
    th = threading.Thread(target=dog2._watch, daemon=True)
    prev = _t.monotonic
    jump = [0.0]
    import pricebot.watchdog as w
    w.time.monotonic = lambda: prev() + jump[0]
    try:
        th.start(); _t.sleep(0.05); jump[0] = 60   # wake up: the clock jumped
        _t.sleep(0.5)
        assert 2 not in fired                       # a sleeping laptop is not a frozen bot
    finally:
        w.time.monotonic = prev
        dog2.stop()


def test_watchdog_names_what_holds_the_bot_up():
    import asyncio, time as _t
    from pricebot.watchdog import Watchdog, keep_beating
    dog = Watchdog(limit=100, check=0.1, slow=0.5, on_freeze=lambda: None).start()

    def slow_database_call():
        _t.sleep(1.2)

    async def main():
        beats = asyncio.create_task(keep_beating(dog, every=0.1))
        await asyncio.sleep(0.3)
        slow_database_call()                       # holds the loop 1.2 s: reported once, with where
        await asyncio.sleep(0.5)
        beats.cancel()
    asyncio.run(main())
    dog.stop()
    assert len(dog.stalls) == 1 and "slow_database_call" in dog.stalls[0][1] and not dog.fired


def test_top_is_ready_from_memory_and_drops_sold_out():
    import time as _t
    db = DB(":memory:")
    sc = Scanner(Config(), db, {}, None)
    calls = []
    real = sc._top_deals
    sc._top_deals = lambda *a: (calls.append(a), real(*a))[1]
    assert sc.warm_top() == 2 and len(calls) == 2              # phones and everything, worked out ahead
    sc.top_deals(limit=5); sc.top_deals(limit=5, section=None)
    assert len(calls) == 2                                     # answered from memory, no 30 s wait
    p = _prod("jumia", "x1", "Samsung Galaxy A57 256GB", 15000, category="mobiles")
    db.record(p)
    sc._top_cache[(None, "mobiles")] = (_t.time() - 5, 60, [(p, analyze(db, p))], db.__dict__.get("stock_version", 0))
    db.mark_out_of_stock(p)
    assert sc.top_deals(limit=5) == [] and len(calls) == 2    # sold out: dropped, without working it all out again
    sc.top_deals(limit=5, brand="Samsung")
    assert sc.warm_top() == 3                                  # and what people asked for is kept ready too


def test_polite_pause_is_kept_but_nobody_waits_for_it():
    import asyncio, time as _t, httpx
    from pricebot.stores.base import Store
    hits = []

    def reply(request):
        hits.append(_t.monotonic())
        return httpx.Response(200, text="<html>ok</html>")

    class Slow(Store):
        name, label, min_delay, max_delay = "t", "T", 0.6, 0.6

    async def main():
        st = Slow.__new__(Slow)
        st.client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
        st._lock, st.blocked_until, st.block_streak, st.on_block = asyncio.Lock(), 0, 0, None
        st.user_agent, st.block_cooldown = "x", 60
        t0 = _t.monotonic()
        await st._get("https://t.example/a")
        first = _t.monotonic() - t0
        await st._get("https://t.example/b")
        await st.client.aclose()
        return first
    first = asyncio.run(main())
    assert first < 0.3                                  # the answer comes back at once
    assert hits[1] - hits[0] >= 0.55                    # the store still sees the same polite spacing


def test_week_answers_from_memory():
    from pricebot.bot import PriceBot
    bot = PriceBot.__new__(PriceBot)
    calls = []

    class FakeDB:
        def weekly_changes(self, days, stores):
            calls.append(tuple(stores)); return {"drops": [], "n": len(calls)}
        def users(self):
            return [{"stores": "jumia,amazon"}, {"stores": "jumia,amazon"}, {"stores": "noon"}]

    class FakeScanner:
        def warm_top(self):
            return 2
    bot.db, bot.scanner = FakeDB(), FakeScanner()
    assert bot._warm_all() == 4 and len(calls) == 2           # each store choice worked out once
    assert bot.week_changes("noon")["n"] in (1, 2) and len(calls) == 2   # /week: from memory, no wait
    bot.week_changes("noon", fresh=True)
    assert len(calls) == 3


def test_codes_are_one_plain_line_each():
    from pricebot.messages import codes_text, code_line
    assert code_line("AAIB25", '25% off with Arab African International Bank "AAIB25". Max discount EGP 750') == \
        "خصم 25% لحد <b>750 ج.م</b> · بكارت البنك العربي الأفريقي بس"
    assert code_line("NBEDEC300", '"NBEDEC300" for 20% off with Amazon using NBE Platinum Credit Cards. Max discount EGP 300') == \
        "خصم 20% لحد <b>300 ج.م</b> · بكارت البنك الأهلي بس"
    ad = "سارع الآن بتفعيل كوبون خصم امازون التالي (WELCOME10) للاستفادة من خصم 10% حتى 150 جنيه مصري للطلبات التي تتجاوز 700 جنيه"
    assert code_line("WELCOME10", ad) == "خصم 10% لحد <b>150 ج.م</b> · للطلبات فوق 700 ج.م · للعملاء الجداد"
    # the coupon site's headline "كود خصم نون 1000 جنيه" is bait: the real cap is the 50
    assert code_line("BK127", "كود خصم نون 1000 جنيه مصر | BK127 خصم 10% حتى 50 جنيه (codezmart.net)") == "خصم 10% لحد <b>50 ج.م</b>"
    codes = [{"store": "amazon", "code": "AAIB25", "details": "25% off. Max discount EGP 750"},
             {"store": "noon", "code": "X1", "details": "خصم 10% حتى 50 جنيه"},
             {"store": "amazon", "code": "SAVE10", "details": "Use SAVE10 for 10% off, max discount EGP 150"}]
    t = codes_text(codes)
    assert t.count("Amazon") == 1 and "سارع" not in t and "50.00" not in t and "off" not in t
    assert t.index("AAIB25") < t.index("SAVE10") < t.index("X1")

def test_pasted_link_of_a_fresh_price_needs_no_store_request():
    import time as _t
    from pricebot.stores.amazon import Amazon
    db = DB(":memory:")
    amz = Amazon(None)
    asked = []
    async def fetch(url):
        asked.append(url)
        return None
    amz.fetch = fetch
    sc = Scanner(Config(), db, {"amazon": amz}, None)
    p = _prod("amazon", "B0FLDJKZ9J", "Samsung Galaxy A57 256GB", 15000, category="mobiles")
    p.url = "https://www.amazon.eg/dp/B0FLDJKZ9J"
    db.record(p)
    got, _ = asyncio.run(sc.check_product("https://www.amazon.eg/-/en/Samsung-Galaxy/dp/B0FLDJKZ9J?th=1&tag=x"))
    assert got is not None and got.price == 15000 and asked == []      # crawled a moment ago: no 20 s wait
    db.con.execute("UPDATE products SET last_seen=?", (_t.time() - 3 * 3600,))
    asyncio.run(sc.check_product("https://www.amazon.eg/dp/B0FLDJKZ9J"))
    assert len(asked) == 1                                              # old price: ask the store again

def test_no_installment_because_those_stores_are_off_says_so():
    from pricebot.bot import PriceBot
    db = DB(":memory:")
    p = _prod("orange", "a1", "Samsung Galaxy A17 128GB", 9000, category="mobiles")
    db.record(p)
    bot = PriceBot.__new__(PriceBot)
    bot.db, bot._queries = db, {}
    db.ensure_user(5)
    db.set_user(5, stores="amazon,jumia")
    db.monthly_search = lambda w, m, b, st: (w, [{"row": db.product("orange:a1")}] if "orange" in st else [])
    said = []
    class Msg:
        async def reply_text(self, text, **k):
            said.append((text, k.get("reply_markup")))
    class U:
        message = Msg()
        class effective_chat: id = 5
    asyncio.run(bot.answer_monthly(U(), db.ensure_user(5), 1500, "موبايل"))
    text, kb = said[0]
    assert "قافلها" in text and "<b>1</b>" in text and STORE_LABELS["orange"] in text, text
    assert kb is not None and "مبلغ أكبر" not in text      # the real reason and the fix, not "try more money"


def test_section_browse_lists_the_things_not_their_parts():
    from pricebot import webexport
    cats = ["mobiles", "لابتوب وكمبيوتر", "ثلاجات وديب فريزر"]
    recs = [["Galaxy A57", 20000, 0, "u", 0, 0, 5]]
    for i in range(6):
        recs.append([f"Lenovo IdeaPad Slim {i}", 30000 + i, 0, "u", 0, 1, 1 + i % 2])
        recs.append([f"HP Victus 15 Gaming Laptop {i}", 40000 + i, 0, "u", 0, 1, 3])
    recs += [["Laptop Charger for Lenovo 65W", 500, 0, "u", 0, 1, 9], ["Keyboard Cover Skin for laptop", 150, 0, "u", 0, 1, 9],
             ["TP-Link 5-Port Switch", 700, 0, "u", 0, 1, 9], ["Laptop Bag 15.6", 9000, 0, "u", 0, 1, 9],
             ["Sharp Refrigerator 18 ft No Frost", 30000, 0, "u", 0, 2, 2], ["Jac Water Dispenser Hot & Cold", 5500, 0, "u", 0, 2, 3]]
    b = webexport.build_browse(recs, cats)
    names = [r[0] for r in b["laptop"]["items"]]
    assert len(names) == 12 and names[0].startswith("HP Victus")      # the laptops, sold by the most stores first
    assert set(b["laptop"]["brands"]) == {"HP", "Lenovo"}
    assert [r[0] for r in b["fridge"]["items"]] == ["Sharp Refrigerator 18 ft No Frost"]   # not the water dispenser
    assert webexport.brand_of("ASUS Vivobook 15") == "ASUS" and webexport.brand_of("lenovo ideapad") == "Lenovo"
    assert webexport.brand_of("2026 Laptop 15") == "" and webexport.brand_of("لابتوب لينوفو") == ""


def test_arabic_line_under_english_titles_on_the_kind_pages():
    from pricebot.ardesc import describe
    assert describe("Fresh 13 KG Automatic Washing Machine 500018892", "washer") == "غسالة هدوم فريش · 13 كيلو · فول أوتوماتيك"
    assert describe("Fresh Washing Machine 09 Kgs Inverter- 500016771", "washer") == "غسالة هدوم فريش · 9 كيلو · إنفرتر"
    assert describe("TORNADO Washing Machine Half Auto 10 Kg White", "washer") == "غسالة هدوم تورنيدو · 10 كيلو · نص أوتوماتيك"
    assert describe("Lenovo LOQ 15IRX9 Gaming Laptop With 15.6 Inch Full HD, Intel Core i7-13650HX 16GB RAM 512GB SSD",
                    "laptop") == "لابتوب ألعاب لينوفو · 15.6 بوصة · Core i7 · رامات 16 جيجا · SSD 512"
    assert describe("Apple MacBook Air 13 inch M2 2022", "laptop") == "لابتوب ماك بوك · 13 بوصة · M2"
    assert describe("LG 43 Inch FHD LED Smart TV 43LM6370PVA", "tv") == "شاشة تلفزيون إل جي · 43 بوصة · فل HD · سمارت"
    assert describe("Beko Refrigerator 350 Liters No Frost,Silver", "fridge") == "ثلاجة بيكو · 350 لتر · نو فروست"
    assert describe("Cardoo Watch 2 Smart Watch - 2.01\" AMOLED, HD Calling", "watch") == "ساعة ذكية · بتتكلم منها · شاشة AMOLED"
    assert describe("JBL Go 4 | Portable Bluetooth Speaker", "audio") == "سبيكر جي بي إل · بلوتوث"
    assert describe("ثلاجة ميني بار فريش ، سعة 50 لتر", "fridge") == ""        # already Arabic: nothing to add


def test_threads_sharing_the_database_never_step_on_each_other():
    import threading, tempfile, os
    from pricebot.db import DB
    path = os.path.join(tempfile.mkdtemp(), "t.db")
    db = DB(path)
    for i in range(300):
        db.record(_prod("jumia", str(i), f"Galaxy A{i} 128GB", 10000 + i))
    db.con.commit()
    errors = []

    def reader():
        try:
            for i in range(400):
                row = db.con.execute("SELECT * FROM products WHERE key=?", (f"jumia:{i % 300}",)).fetchone()
                assert row is not None
                assert len(db.con.execute("SELECT key FROM products WHERE last_price>?", (10100,)).fetchall()) == 199
        except Exception as e:          # the old shared connection: "bad parameter or other API misuse"
            errors.append(repr(e))
    ts = [threading.Thread(target=reader) for _ in range(6)]
    for t in ts: t.start()
    for t in ts: t.join()
    assert not errors, errors[:2]
    cur = db.con.execute("UPDATE products SET title=title WHERE key LIKE 'jumia:1%'")
    assert cur.rowcount == 111 and [r["key"] for r in db.con.execute("SELECT key FROM products LIMIT 2")]


def test_jumia_links_carry_the_owners_jumia_force_code():
    from pricebot.links import jumia_link, shop
    page = "https://www.jumia.com.eg/ar/samsung-galaxy-a26-5g-6gb-ram-128gb-black-135131502.html"
    # exactly where the link Jumia Force's own dashboard made for this phone (jmia.io/EWsyfdE) redirects
    assert jumia_link(page, "SA024MP1ZR0JLNAFAMZ") == (
        "https://aal4.adj.st/eg/d/SA024MP1ZR0JLNAFAMZ?adjust_t=1hao9f64_1heefw7z&adjust_campaign=JF_Affiliate_EG"
        "&adjust_deeplink=jumia%3A%2F%2Feg%2Fd%2FSA024MP1ZR0JLNAFAMZ%3Fadj_label%3Dcasid%2Aa644b2dc-85e3-4c7a-a7c9-2e6c1fe1b3ef"
        "%5Etype%2Ajforce&adjust_redirect=https%3A%2F%2Fwww.jumia.com.eg%2Far%2Fsamsung-galaxy-a26-5g-6gb-ram-128gb-black-"
        "135131502.html%3Futm_source%3DJFORCE%26utm_medium%3DJF_Affiliate%26utm_campaign%3DJF_Affiliate_EG%26adj_label%3D"
        "casid%2Aa644b2dc-85e3-4c7a-a7c9-2e6c1fe1b3ef%5Etype%2Ajforce")
    # no Jumia SKU (an old numeric id): the product page itself with the code; an old query is dropped
    plain = jumia_link(page + "?foo=1", "135131502")
    assert plain.startswith(page + "?utm_source=JFORCE&") and "foo" not in plain and "a644b2dc" in plain
    for other in ("https://btech.com/ar/x.html", "https://www.amazon.eg/dp/B0CZ38KQQH", "https://www.jumia.com.eg/ar/phones/"):
        assert jumia_link(other, "SA024MP1ZR0JLNAFAMZ") == other
    # rows, products and plain links all work
    row = {"url": page, "sku": "SA024MP1ZR0JLNAFAMZ", "store": "jumia"}
    assert shop(row).startswith("https://aal4.adj.st/eg/d/SA024MP1ZR0JLNAFAMZ?")
    assert shop(Product(store="jumia", sku="SA024MP1ZR0JLNAFAMZ", title="A26", price=10000.0, url=page)) == shop(row)
    assert shop(page).startswith(page + "?utm_source=JFORCE")
    assert shop({"url": "https://btech.com/x.html"}) == "https://btech.com/x.html"
    from pricebot.stores.base import Store
    assert Store.affiliate_url(None, Product(store="jumia", sku="SA024MP1ZR0JLNAFAMZ", title="A26", price=1.0, url=page)) == shop(row)


def test_a_coupon_for_the_whole_store_says_so_and_the_rest_come_10_at_a_time():
    from pricebot.messages import coupon_digest_text
    phones = []
    for i in range(23):
        p = Product("noon", f"n{i}", f"Samsung Galaxy A{i:02d}", 9000.0 + i * 100, "https://www.noon.com/egypt-ar/x", brand="Samsung")
        p.coupon_price = p.price - 50
        phones.append(p)
    coupon = "كوبون من نون: خصم 10% (أقصى توفير 50 ج.م) — الكود: 33AA"
    whole = coupon_digest_text("Noon", coupon, phones, ("Samsung",), everywhere=3116)
    assert "كود عام: شغال على أي حاجة تقريبًا في Noon" in whole and "\n1. " not in whole and "أرخص موبايلات" not in whole
    assert "<code>33AA</code>" in whole and "شغال على 23 منتج" not in whole and "منتج كمان" not in whole
    some = coupon_digest_text("Noon", coupon, phones, ("Samsung",))
    assert "شغال على 23 منتج" in some and "كود عام" not in some and some.count("\n1") >= 1
    nxt = coupon_digest_text("Noon", coupon, phones, ("Samsung",), start=20)
    assert "الموبايلات من 21 لـ 23 من 23" in nxt and "21. " in nxt and "23. " in nxt and "\n20. " not in nxt


def test_amazon_links_carry_the_owners_tracking_id_once_there_is_one():
    import os
    from pricebot.links import direct_url, shop
    from pricebot.stores.amazon import Amazon
    dp, search = "https://www.amazon.eg/dp/B0CZ38KQQH", "https://www.amazon.eg/s?k=Samsung+A57"
    p7 = direct_url("amazon", "https://phones7.com/en/eg/stores/amazon-en/?phnid=1&vrs=2", "Samsung Galaxy A57 8 GB RAM 256 GB Navy")
    assert p7 == "https://www.amazon.eg/s?k=Samsung+Galaxy+A57+8GB+RAM+256GB+Navy"
    a = Amazon.__new__(Amazon)
    old = os.environ.pop("AMAZON_TAG", None)
    try:
        assert shop(dp) == dp and shop(search) == search
        os.environ["AMAZON_TAG"] = "test-21"
        assert shop(dp) == dp + "?tag=test-21" and shop(search) == search + "&tag=test-21" and shop(shop(dp)) == shop(dp)
        assert shop("https://btech.com/dp/x") == "https://btech.com/dp/x" and "tag=" not in shop("https://www.noon.com/egypt-ar/")
        # a phones7 price has no Amazon number: the button must never open amazon.eg/dp/p7-...
        assert a.affiliate_url(Product(store="amazon", sku="p7-1-2", title="A57", price=1.0, url=p7)) == p7 + "&tag=test-21"
    finally:
        os.environ.pop("AMAZON_TAG", None)
        if old is not None:
            os.environ["AMAZON_TAG"] = old


def test_noon_offers_read_from_phones7_open_noon_with_the_owners_code():
    from pricebot.links import NOON_AFF_ID, direct_url, shop
    p7 = "https://phones7.com/en/eg/stores/noon-en/?phnid=12330&vrs=1"
    assert direct_url("noon", p7, "Samsung Galaxy A57 8 GB RAM 256 GB Lilac") == \
        "https://www.noon.com/egypt-ar/search/?q=Samsung+Galaxy+A57+8GB+RAM+256GB+Lilac"
    assert direct_url("noon", p7, "Iphone 17 Pro Max 12 GB RAM 512 GB Deep Blue").endswith("?q=Iphone+17+Pro+Max+512GB+Deep+Blue")
    db = DB(":memory:")
    db.record(Product(store="noon", sku="p7-1", title="Samsung Galaxy A57 8 GB RAM 256 GB Lilac", price=31000.0, url=p7,
                      brand="samsung", category="mobiles"))
    row = db.product("noon:p7-1")
    assert row["url"].startswith("https://www.noon.com/egypt-ar/") and NOON_AFF_ID in shop(row)


def test_noon_links_carry_the_owners_noon_affiliate_code():
    from pricebot.links import noon_link, shop
    code = "utm_source=C1000264L&utm_medium=AFF905e50fafe7a&utm_campaign=CMP2ce0b63a6a1anoon"
    search = "https://www.noon.com/egypt-ar/search/?q=Samsung+Galaxy+A26"
    # what the noon Affiliates dashboard's own link (s.noon.com/tZ2KKAKJRcg) for this search lands on
    assert noon_link(search) == search + "&" + code
    assert noon_link("https://www.noon.com/egypt-ar/") == "https://www.noon.com/egypt-ar/?" + code
    assert noon_link(noon_link(search)) == noon_link(search)            # never twice
    for other in ("https://www.noon.com/uae-en/", "https://btech.com/x.html", "https://www.amazon.eg/dp/B0CZ38KQQH"):
        assert noon_link(other) == other
    assert shop({"url": search, "sku": "N1", "store": "noon"}) == search + "&" + code
    assert shop(Product(store="noon", sku="N1", title="A26", price=1.0, url=search)) == search + "&" + code
    from pricebot.messages import STORE_HOME
    assert code in shop(STORE_HOME["noon"])


def test_the_owners_noon_coupon_stands_in_for_other_affiliates_everyday_codes():
    from pricebot.links import everyday_noon, own_coupon
    for t in ("كود خصم نون 200 جنيه مصر | 33AA خصم 10% حتى 50 جنيه (codezmart.net)",
              'Use coupon "OM30" for 10% off from noon. 5% off for returning users.', "كوبون من نون: خصم 10%",
              "كوبون من نون: خصم 10% (أقصى توفير 50 ج.م)"):
        assert everyday_noon(t), t
    for t in ("خصم 15% حتى 300 جنيه", "خصم 10% حتى 500 جنيه", "خصم 10% لعملاء بنك CIB", "كود خصم نون سوبر ماركت (CM92)",
              "خصم 100 جنيه", "خصم 20% على الموبايلات"):
        assert not everyday_noon(t), t
    assert own_coupon("noon", "كوبون من نون: خصم 10% (أقصى توفير 50 ج.م) — الكود: 33AA").endswith("— الكود: MOBEG")
    assert own_coupon("noon", "كوبون من نون: خصم 20% — الكود: BIG20").endswith("BIG20")
    mine = own_coupon("noon", "كود نون من phones7 — الكود: NU100")
    assert mine == "كوبون من نون: خصم 10% (أقصى توفير 50 ج.م) — الكود: MOBEG"       # one coupon with the rest of noon's
    assert mine.endswith("— الكود: MOBEG") and "phones7" not in mine and "10%" in mine and own_coupon("noon", mine) == mine
    assert own_coupon("amazon", "كود أمازون من phones7 — الكود: AMZ1").endswith("AMZ1")
    assert own_coupon("amazon", "خصم 10% — الكود: AM10").endswith("AM10")
    db = DB(":memory:")
    db.save_codes([{"store": "noon", "code": "33AA", "details": "33AA خصم 10% حتى 50 جنيه"},
                   {"store": "noon", "code": "BANK", "details": "خصم 15% حتى 500 جنيه لعملاء بنك مصر"},
                   {"store": "amazon", "code": "AM10", "details": "خصم 10%"},
                   {"store": "vodafone", "code": "V1", "details": "x"}])
    got = [(c["store"], c["code"]) for c in db.codes()]
    assert ("noon", "33AA") not in got and ("noon", "BANK") in got and ("noon", "MOBEG") in got
    assert got.index(("amazon", "AM10")) < got.index(("noon", "MOBEG")) < got.index(("vodafone", "V1"))
    db.con.execute("INSERT INTO products(key, store, sku, title, url) VALUES('noon:1','noon','1','A26','u')")
    db.con.execute("UPDATE products SET coupon='كوبون من نون: خصم 10% (أقصى توفير 50 ج.م) — الكود: 33AA' WHERE key='noon:1'")
    assert db.own_noon_codes() == 1 and db.own_noon_codes() == 0
    assert db.con.execute("SELECT coupon FROM products").fetchone()[0].endswith("— الكود: MOBEG")


def test_alert_mixups_found_on_18_dec_stay_fixed():
    from pricebot.stores.mobilaty import mobilaty_sku
    assert mobilaty_sku("رمز المنتج 8806099") == "8806099" and mobilaty_sku("SKU: 194644213954") == "194644213954"
    for box in ("رمز المنتج XIAOMI-BAND-11", "SKU: Y500", "رمز المنتج 11", "Redmi-Note-17-5G", ""):
        assert mobilaty_sku(box) == "", box          # 'Band 11' and 'Band 10' were both 'mobilaty:11'...
    from pricebot.stores.amazon import parse_coupon
    assert parse_coupon("تسجيل الدخول للاستفادة من الكوبون. 25% discount with CIB SWYPE بطاقات.", 70000) == (None, None)
    assert parse_coupon("وفّر 5% مع القسيمة", 1000)[1] == 950
    from pricebot.bot import bold_only
    assert bold_only("📉 سعره نزل <b>73%</b> نزول حقيقي") == "📉 سعره نزل <b>73%</b> نزول حقيقي"
    assert bold_only("<i>x</i> & <b>1</b>") == "&lt;i&gt;x&lt;/i&gt; &amp; <b>1</b>"
    # a one-reading spike is not a drop
    db = DB(":memory:")
    now = int(time.time())
    p = Product("noon", "pump", "Breast Pump", 2499.0, "https://www.noon.com/egypt-ar/x")
    for i, price in enumerate((2499.0, 2499.0, 2499.0, 7500.0)):
        db.con.execute("INSERT INTO prices VALUES(?,?,?)", (p.key, price, now - (10 - i) * DAY))
    db.con.execute("INSERT INTO prices VALUES(?,?,?)", (p.key, 2499.0, now))
    d = analyze(db, p, now)
    assert d.drop_vs_prev == 0 and d.drop_vs_avg == 0, (d.drop_vs_prev, d.drop_vs_avg)
    from pricebot.bot import PriceBot
    from pricebot.deals import DealInfo
    big = DealInfo(price=1, avg30=None, min30=None, max30=None, prev=None, all_time_low=None, points=20, drop_vs_avg=55)
    assert PriceBot.snipe(big) == big.has_history
    big.drop_vs_avg = 20
    assert PriceBot.snipe(big) is False


def test_a_storage_size_written_against_its_unit_is_found():
    from pricebot.catalog import matches, query_terms
    from pricebot.messages import price_text
    has = lambda q, t: matches(t, query_terms(q))
    # Alsheikh's S26 FE 512 at 44,000 was missing from the list: "512" didn't match "512GB"
    t = "سامسونج S26 FE 5G - ثنائي الشريحة مع eSIM - ضمان محلي - 512GB / 8GB RAM / جرافيت"
    assert has("s26 fe 512", t) and has("s26 fe 512gb", t) and has("s26 fe 512 جيجا", t) and not has("s26 fe 256", t)
    assert has("سامسونج اس 26 اف اي 512 جيجابايت", t)
    assert has("غسالة 7", "غسالة توشيبا 7kg") and has("شاحن 45", "شاحن سامسونج 45W")
    assert not has("iphone 16", "Apple iPhone 15 Pro 16GB") and not has("شاشة 55", "شاشة G55C") and not has("fold 8", "Galaxy Fold 7 8GB")
    db = DB(":memory:")
    names = ("alsheikh", "jumia", "raya", "orange", "vodafone", "dream2000", "twob", "mobilaty")
    for i, st in enumerate(names):
        db.record(Product(store=st, sku=f"X{i}", title="Samsung Galaxy S26 FE 5G 512GB / 8GB RAM", price=44000.0 + i * 1000,
                          url=f"https://x/{i}", brand="samsung", category="mobiles"))
    db.con.execute("UPDATE products SET last_seen=last_seen-? WHERE store='raya'", (30 * 3600,))
    rows = db.search("s26 fe 512")
    out = price_text("s26 fe 512", rows, {}, {})
    assert len(rows) == 8 and all(f"\n{n}. " in out for n in range(1, 9)), out     # every store is listed
    assert [ln for ln in out.splitlines() if "🕒" in ln] == [ln for ln in out.splitlines() if "Raya" in ln], out


def test_a_page_with_several_versions_never_mixes_their_prices():
    import asyncio, tempfile
    from pricebot.scanner import Scanner
    with tempfile.TemporaryDirectory() as tmp:
        db = DB(os.path.join(tmp, "t.db"))
        url = "https://eshop.orange.eg/ar/smart-phones/p/redmi-note-15-pro-5g"
        v = lambda gb, price: Product(store="orange", sku=f"238-{gb}", title=f"Redmi Note 15 Pro 5G 12/{gb} GB", price=price,
                                      url=url, brand="xiaomi", category="mobiles")
        for p in (v(256, 26999), v(512, 29999)):
            db.record(p, time.time() - 20 * 3600)

        class Page:
            name, label, blocked = "orange", "Orange", False
            found = [v(256, 26500), v(512, 29500)]
            def owns(self, u): return True
            async def fetch_versions(self, u): return self.found
        sc = Scanner.__new__(Scanner)
        sc.db, sc.stores = db, {"orange": Page()}
        # a watch on the 512 gets the 512's price, not the page's cheapest
        p, _ = asyncio.run(sc.check_product(url, "orange:238-512"))
        assert p.price == 29500 and db.product("orange:238-512")["last_price"] == 29500
        assert db.product("orange:238-256")["last_price"] == 26999
        p, _ = asyncio.run(sc.check_product(url, "orange:238-512"))          # read a moment ago: still the 512
        assert p.key == "orange:238-512" and p.price == 29500
        # the page shows only another version: the saved price stays as it was
        Page.found = [v(256, 26000)]
        assert asyncio.run(sc.fetch_same(Page(), db.product("orange:238-512"))) is None
        db.con.close()


def test_every_way_to_write_a_thing_finds_the_same_products():
    db = DB(":memory:")
    for i, (t, pr, cat) in enumerate((
            ("ثلاجة سامسونج 18 قدم نوفروست", 30000, None), ("Samsung Refrigerator 420 Liters Silver", 31000, None),
            ("مبرد مياه مع ثلاجة 3 حنفيات", 6000, None), ("LG غسالة 8 كجم فول اوتوماتيك", 20000, None),
            ("LG Washing Machine 8 KG Silver", 21000, None), ("LG غسالة أطباق 14 فرد 8 برامج", 25000, None),
            ("تكييف شارب 1.5 حصان بارد", 26000, None), ("Sharp Split Air Conditioner 1.5 HP Cool", 25500, None),
            ("تكييف شارب 2.25 حصان بارد", 36000, None), ("ديكاتلون نظارة سباحة", 350, None),
            ("كاتل كهربائي 1.7 لتر", 600, None), ("Dell Inspiron 5590 Laptop i5", 16500, None),
            ("مكواة بخار فيليبس", 1500, None), ("Apple iPad 11 128GB", 20000, None), ("Uniq Case for iPhone 17", 999, None),
            ("حذاء نايكي الرياضي", 2000, None), ("سماعة رأس للألعاب ريدراجون", 900, None))):
        db.record(_prod("jumia", f"s{i}", t, pr, category=cat))
    got = lambda q: {r["title"] for r in db.search(q)}
    for group in (["ثلاجة سامسونج", "تلاجة سامسونج", "samsung fridge", "samsung refrigerator"],
                  ["غسالة lg 8 كيلو", "غسالة ال جي 8 كجم", "lg washing machine 8kg"],
                  ["تكييف شارب 1.5 حصان", "تكيف شارب 1.5hp", "sharp air conditioner 1.5 hp"],
                  ["كاتل", "غلاية", "kettle"], ["ايباد", "ipad", "اي باد"], ["كوتشي نايكي", "حذاء رياضي نايكي"]):
        assert len({frozenset(got(q)) for q in group}) == 1 and got(group[0]), (group, [got(q) for q in group])
    assert len(got("تلاجة سامسونج")) == 2 and len(got("تكيف شارب 1.5 حصان")) == 2
    assert not any("أطباق" in t for t in got("غسالة ال جي"))
    assert got("kettle") == {"كاتل كهربائي 1.7 لتر"}              # not Decathlon ("ديـكاتل‌ـون")
    assert got("ipad") == {"Apple iPad 11 128GB"}                  # not everything Apple makes
    assert not any("Dell" in t for t in got("مكواة"))              # "iron" isn't in "Inspiron"
    assert got("سماعة") == {"سماعة رأس للألعاب ريدراجون"}          # gaming isn't a toy


def test_phones_written_any_way_are_phones_and_found():
    from pricebot.catalog import is_accessory_title, looks_like_brand_phone, normalize_brand
    from pricebot.verify import model_key
    phone = lambda t, p: looks_like_brand_phone(normalize_brand(None, t), t, p) and not is_accessory_title(t)
    for t, p in (("انفنيكس Hot 70 - رامات 8 جيجا - 256 جيجا بايت - برتقالي", 13999), ("Oppo Find X10", 77999),
                 ("HONOR 600 5G Smart Phone (8/256) - Black", 28899), ("OPPO A6X 4G Smart Phone 4/64 - Ice Blue", 9999),
                 ("Infinix Note 60 Pro", 24999), ("Infinix Note 60، سعة 8 جيجابايت، سعة تخزين 256 جيجابايت (واتش 5)", 20490), ("Samsung Galaxy A57 8/256GB + Watch 9 free", 33000), ("Honor X7e Plus 5G Smart Phone (6/128) - Black + Honor X7e Earbuds", 16299)):
        assert phone(t, p), t
    for t, p in (("Apple Original iPhone 18 Pro Silicone Case with MagSafe - Olive", 3799), ("ريدمي Buds 8 لايت - أسود", 1649),
                 ("ظهر زجاجي خلفي عالي الجودة لهاتف سامسونج Galaxy S22 Ultra 5G", 1500), ("بطاقة موبايل ليجند 1783 ماسة", 2311),
                 ("شاومي خلاط ذكي BHR5961GB - أبيض", 7450), ("سامسونج جالاكسي واتش 9 – 40mm, كريمي", 14050),
                 ("تي بي لينك M7350  4G LTE موبايل راوتر واي فاي - أسود", 3999),
                 ("كاسبرسكي Small اوفيس سيكيورتي 6 أجهزه موبايل", 8999), ("iPhone Duo Folio with Kickstand - Taupe", 15500)):
        assert not phone(t, p), t
    assert model_key("apple", "iPhone 18 Pro 2TB Black") == "apple|iphone18pro|2048"
    assert model_key("samsung", "Samsung Galaxy S26 Ultra 12-256") == "samsung|s26ultra|256"
    assert model_key("samsung", "سامسونج S26 Ultra 5G - 1T/16 / أسود") == "samsung|s26ultra|1024"
    assert model_key("oppo", "Oppo Reno15 F") != model_key("oppo", "Oppo Reno15")
    db = DB(":memory:")
    for i, t in enumerate(("iPhone 17 Pro Max 256GB Blue", "ابل ايفون 17 برو ماكس - 256 جيجا بايت - فضي", "ابل ايفون 17 - 256 جيجا - اسود",
                           "iPhone 17 Pro Max 512GB Blue")):
        db.record(_prod("jumia", f"p{i}", t, 60000 + i, category="mobiles"))
    db.record(_prod("jumia", "c", "Uniq Case iPhone 17 Pro Max 256", 999))
    for q in ("ايفون17 بروماكس 256", "iphone 17 promax 256gb", "موبايل ايفون 17 برو ماكس 256 جيجا"):
        assert [r["sku"] for r in db.search(q)] == ["p0", "p1"], q


def test_a_phone_search_never_answers_with_a_cover_or_another_maker():
    db = DB(":memory:")
    db.record(_prod("noon", "a", "Huawei nova 15 Max", 18241, category="mobiles"))
    db.record(_prod("jumia", "b", "جراب هاتف شفاف مغناطيسي لجهاز Huawei Nova 15 Max", 180))
    db.record(_prod("amazon", "c", "موبايل سبارك جو 3 بشاشة 120 هرتز، بديل سامسونج، 4 جيجا 64 جيجا", 7990, category="mobiles"))
    db.record(_prod("twob", "d", "Samsung Galaxy A08 4/64 GB", 8000, category="mobiles"))
    assert [r["sku"] for r in db.search("huawei nova 15")] == ["a"]
    assert [r["sku"] for r in db.search("موبايل سامسونج")] == ["d"]
    assert [r["sku"] for r in db.search("جراب nova 15 max")] == ["b"]
    db.record(_prod("jumia", "e", "شاحن سريع لهواتف ايفون", 200))
    db.record(_prod("jumia", "f", "ابل ايفون 17 - 256 جيجا - ازرق", 60000, category="mobiles"))
    assert [r["sku"] for r in db.search("ايفون")] == ["f"]
    assert {r["sku"] for r in db.search("موبايل")} == {"a", "c", "d", "f"}
    assert [r["sku"] for r in db.search("ايفون 17 احمر")] == ["f"]          # not in red: the phone all the same
    db.record(_prod("amazon", "g", "بطارية بديلة عامة لهاتف سامسونج جالاكسي إس 22 ألترا", 1800))
    assert [r["sku"] for r in db.search("بطارية سامسونج s22 ultra")] == ["g"]
    assert db.search("بطارية سامسونج s22") == []             # that one is for the Ultra: it does not fit


def test_a_budget_understands_every_spelling_of_the_section():
    from pricebot.query import main_item_pattern, split_section
    for group in (("تكييف", "تكيف", "مكيف", "air conditioner"), ("ثلاجة", "تلاجة", "ثلاجه", "fridge"), ("لابتوب", "لاب توب", "laptop"),
                  ("غسالة", "غساله", "washing machine"), ("تابلت", "tablet")):
        got = {split_section(w + " سامسونج")[0] for w in group}
        assert len(got) == 1 and None not in got, (group, got)
        assert len({main_item_pattern(w) for w in group}) == 1, group
    db = DB(":memory:")
    for i, (t, pr) in enumerate((("Dell Inspiron 5400", 16000), ("لابتوب لينوفو V15", 17000), ("HP Laptop 15 i3", 18000),
                                 ("Canon MAXIFY BX110 Compact Printer", 15000), ("شنطة لابتوب ضهر", 900),
                                 ("Elago Slim Hard Case for MacBook Air 13", 2299))):
        db.record(_prod("jumia", f"b{i}", t, pr))
    db.con.execute("UPDATE products SET category='لابتوب وكمبيوتر'")
    assert {m["row"]["sku"] for m in db.budget_search("لاب توب", None, 20000)[1]} == {"b0", "b1", "b2"}
    assert db.budget_search("ماك بوك", None, 20000)[1] == []
    assert split_section("مناديل") == (None, "مناديل")


def test_a_new_process_goes_on_with_the_phones_where_the_last_one_stopped():
    import time, types
    from pricebot.health import StoreRun
    from pricebot.scanner import Scanner
    from pricebot.stores.vodafone import Vodafone
    db = DB(":memory:")

    def process():
        store = Vodafone(None, "")
        store._pages = [f"/ar/prod/samsung-galaxy-a{i}-5g-smart-phone-256gb" for i in range(100, 200)]
        run = StoreRun(tried=1, products=5)
        return store, types.SimpleNamespace(db=db, stores={"vodafone": store}, store_runs={"vodafone": run},
                                            PHONES_FRESH=Scanner.PHONES_FRESH)
    now = time.time()
    store, sc = process()
    Scanner._load_phone_cursors(sc, now)
    assert len(store.priority()) == 100                             # nothing read yet: all of them
    Scanner._save_phone_cursors(sc, now)
    seen = set()
    for _ in range(12):
        store, sc = process()                                       # the next cloud run is a new process
        Scanner._load_phone_cursors(sc, now + 700)
        share = store.priority()
        assert 0 < len(share) == store.PHONES_PER_RUN < 100
        seen |= {p for p, _ in share}
        Scanner._save_phone_cursors(sc, now + 700)
    assert len(seen) == 100                                         # and every phone gets its turn
    store, sc = process()
    Scanner._load_phone_cursors(sc, now + 86400)
    assert len(store.priority()) == 100                             # off for a day: read them all


def test_the_cloud_answers_people_while_it_crawls():
    import asyncio, types
    from pricebot import cloud
    db = DB(":memory:")
    seen = []

    async def main():
        done = asyncio.Event()

        async def get_updates(**kw):
            await asyncio.sleep(0.01)
            return [types.SimpleNamespace(update_id=len(seen) + 1)] if len(seen) < 3 else []

        async def process_update(u):
            seen.append(u.update_id)
            assert not done.is_set()                                # answered before the crawl ended
        bot = types.SimpleNamespace(db=db, app=types.SimpleNamespace(
            bot=types.SimpleNamespace(get_updates=get_updates), process_update=process_update))
        task = asyncio.create_task(cloud.pump_updates(bot, 0, done))
        await asyncio.sleep(0.3)                                    # the crawl
        done.set()
        return await task
    assert asyncio.run(main()) == 3 and seen == [1, 2, 3]


def test_made_up_was_prices_and_misread_coupons_are_dropped():
    db = DB(":memory:")
    p = _prod("jumia", "x", "LG مكيف هواء هيرو 1.5 حصان", 18799, list_price=100000)
    p.coupon, p.coupon_price = "100%", 3000
    db.record(p)
    row = db.product(p.key)
    assert row["last_list_price"] is None and row["coupon_price"] is None


def test_the_codes_message_escapes_its_store_links():
    import re
    from pricebot.messages import codes_text
    text = codes_text([{"store": "noon", "code": "MOBEG", "details": "خصم 10%", "expires": None, "first_seen": 0, "last_seen": 0}])
    assert "utm_source" in text and not re.search(r"&(?!amp;|lt;|gt;|quot;|#)", text), text

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_the_arabic_line_says_exactly_what_a_thing_is():
    from pricebot.arname import arabic_line, exact_name
    from pricebot.arnouns import WHICH
    cases = {
        "Dolphin Silicone Swim Training Short Fins - Blue": "زعانف سباحة", "QSHOP Soft Silicone Diving Fins High Elasticity": "زعانف سباحة",
        "Defacto Baby Boy Cotton Shorts": "شورت", "Stainless Steel Kitchen Scissors": "مقص", "Generic Fast Popcorn Machine With Hot Air": "ماكينة فشار",
        "Deli Hidden Office Stapler": "دباسة", "DELL Inspiron 3530 Intel Core i7-1355U 1TB SSD 16GB DDR4": "لابتوب",
        "UNIQ HYBRID IPHONE 18 PRO MAGCLICK CHARGING LINO - RED": "جراب موبايل", "Laptop Socket Dc Power Samsung Without Flat": "قطعة غيار لابتوب",
        "Illy Intenso Capsules 100% Arabica": "كبسولات قهوة", "TP-Link AC750 RE200 Dual Band Wi-Fi Range Booster": "مقوي شبكة",
    }
    for title, want in cases.items():
        assert exact_name(title) == want, (title, exact_name(title))
    assert arabic_line("Dolphin Silicone Swim Training Short Fins - Blue") == "زعانف سباحة · سيليكون · قصير · للتمرين"
    assert "جرام" not in arabic_line("sandisk Ultra Flair 256GB USB 3.0 Flash Drive, SDCZ73-256G-I35")
    assert "رجالي وحريمي" in arabic_line("Kieslect Smart Watch for Men and Women")
    assert exact_name("ثلاجة فريش 14 قدم") is None and exact_name("Samsung Galaxy A57", "mobiles") is None
    assert all(ways[-1][0] == "" for ways in WHICH.values())          # every pair ends in a name for the rest


def test_an_arabic_search_finds_english_titles_of_things_outside_the_dictionary():
    db = DB(":memory:")
    now = int(time.time())
    for i, (t, cat, p) in enumerate([
            ("SPURT Silicon Swimming Fins, Size 39-40 Purple", "رياضة وألعاب أطفال", 900), ("QSHOP Soft Silicone Diving Fins", None, 558),
            ("زعانف غوص وسباحة سيليكون", None, 440), ("رفادات حذاء نيوبرين سوداء للجزء الأمامي من القدم مع زعانف", None, 57),
            ("Laptop Socket DC Power Dell Without Flat", "لابتوب وكمبيوتر", 175), ("لابتوب ديل انسبايرون 15", "لابتوب وكمبيوتر", 20000),
            ("Dell Vostro 3520 Laptop", "لابتوب وكمبيوتر", 21000), ("لابتوب لينوفو IdeaPad", "لابتوب وكمبيوتر", 19000)]):
        db.record(Product(store="amazon", sku=str(i), title=t, price=p, url=f"https://x/{i}", category=cat), now=now)
    found = {r["last_price"] for r in db.search("زعانف")}
    assert found == {900, 558, 440}, found
    assert {r["last_price"] for r in db.search("زعانف سباحة")} >= {900, 558}
    assert {r["last_price"] for r in db.search("لابتوب")} == {20000, 21000, 19000}


def test_budget_ranges_and_iphone_cases():
    from pricebot.query import asks_for_an_add_on, parse_budget
    b = parse_budget("10-20 الف موبايل")
    assert (b.words, b.low, b.high) == ("موبايل", 10000, 20000)
    b = parse_budget("ميزانية 5000 خلاط")
    assert (b.words, b.low, b.high) == ("خلاط", None, 5000)
    assert asks_for_an_add_on("ايفون pro جرابات") and asks_for_an_add_on("كفرات ايفون") and not asks_for_an_add_on("ايفون بشاحن")
    from pricebot.catalog import matches, query_terms
    assert matches("ام اس اي Prestige 13.3 inch", query_terms("ام اس اي 13.3 inch"))


def test_the_laptop_leaves_telegram_to_an_always_on_server():
    import asyncio
    from pricebot import handoff
    from pricebot.bot import PriceBot
    real, sent = handoff._gh, []

    async def job(c):
        sent.append(c)

    async def case(answer):
        async def gh(*a, **k):
            if isinstance(answer, Exception):
                raise answer
            return {"value": str(answer)}
        handoff._gh = gh
        on = await handoff.server_is_on()
        await PriceBot._unless_server(job)(on)
        return on
    try:
        assert asyncio.run(case(int(time.time()) - 60)) is True and sent == []
        assert asyncio.run(case(RuntimeError("gh timed out"))) is True       # GitHub down: the server was just on
        assert asyncio.run(case(int(time.time()) - 3600)) is False and sent == [False]
        assert asyncio.run(case(RuntimeError("gh: Not Found (HTTP 404)"))) is False
    finally:
        handoff._gh, handoff.SERVER_ON, handoff._server_seen = real, False, 0.0


def test_the_server_leaves_alerts_to_the_laptop_while_it_is_on():
    import asyncio
    from types import SimpleNamespace as NS
    from pricebot import handoff
    from pricebot.bot import PriceBot
    values, wrote = {"LAPTOP_SEEN": str(int(time.time()) - 60)}, []

    class Http:
        async def get(self, url, **k):
            return NS(status_code=200, json=lambda: {"value": values["LAPTOP_SEEN"]})

        async def patch(self, url, json, **k):
            values[json["name"]] = json["value"]
            wrote.append(json["name"])
            return NS(status_code=204)

    async def nothing():
        return None
    keep, handoff.keep_cloud_chain = handoff.keep_cloud_chain, nothing
    old = {k: os.environ.get(k) for k in ("RUNNER", "GH_TOKEN", "GH_REPO")}
    os.environ.update(RUNNER="server", GH_TOKEN="x", GH_REPO="a/b")
    bot = NS(http=Http(), scanner=NS(quiet=False))
    try:
        asyncio.run(PriceBot.heartbeat(bot, None))
        assert bot.scanner.quiet and wrote == ["SERVER_SEEN"]
        values["LAPTOP_SEEN"] = str(int(time.time()) - 3600)              # the laptop went off
        asyncio.run(PriceBot.heartbeat(bot, None))
        asyncio.run(PriceBot.heartbeat(bot, None))                        # its own heartbeat isn't the laptop's
        assert not bot.scanner.quiet and wrote[1:] == ["SERVER_SEEN", "LAPTOP_SEEN"] * 2
    finally:
        handoff.keep_cloud_chain = keep
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def test_a_wrong_brand_from_the_store_does_not_hide_a_product_in_a_budget_search():
    db = DB(":memory:")
    db.record(Product(store="raya", sku="1", title="غسالة ملابس هايسنس فول اوتوماتيك بتكنولوجيا الانفرتر، تحميل امامي، 10 كجم",
                      price=22299, url="https://x/1", brand="tecno", category="غسالات"))
    db.record(Product(store="raya", sku="2", title="غسالة ملابس زانوسي فول اوتوماتيك 7 كجم", price=18000, url="https://x/2",
                      brand="zanussi", category="غسالات"))
    assert [r["row"]["last_price"] for r in db.budget_search("غساله هايسنس انفرتر", None, 25000)[1]] == [22299]


def test_a_round_price_after_a_name_is_a_budget():
    from pricebot.query import bare_budget, parse_budget
    for text, words, high in [("ثلاجة 20000", "ثلاجة", 20000), ("A57 ١٥٠٠٠", "A57", 15000), ("غسالة 8 كيلو 15000 جنيه", "غسالة 8 كيلو", 15000)]:
        b = parse_budget(bare_budget(text))
        assert (b.words, b.high) == (words, high), (text, b)
    for text in ["ثلاجة 512", "S26 512", "RTX 4070", "15000", "ايفون 17", "بنطلون 501"]:
        assert bare_budget(text) is None, text


def test_a_phone_over_the_budget_is_not_answered_with_its_cases():
    db = DB(":memory:")
    for i, (t, cat, p) in enumerate([("Samsung Galaxy A57 5G 256GB 8GB RAM", "mobiles", 21000), ("Samsung Galaxy A57 128GB", "mobiles", 19000),
                                     ("جراب ظهر لهاتف سامسونج جالاكسي A57 - شفاف", "إكسسوارات موبايل", 219)]):
        db.record(Product(store="twob", sku=str(i), title=t, price=p, url=f"https://x/{i}", category=cat))
    assert db.budget_search("A57", None, 15000)[1] == []
    assert [r["row"]["last_price"] for r in db.budget_search("جراب A57", None, 15000)[1]] == [219]
    assert {r["row"]["last_price"] for r in db.budget_search("A57", None, 20000)[1]} == {19000}


# ---------- alerts worth sending ----------
def _fallen(db, p, was, days=6, others=()):
    """A product seen at `was` for some days, then at its price now; other stores sell the same model."""
    import dataclasses
    now = int(time.time())
    for n in range(days, 0, -1):
        db.record(dataclasses.replace(p, price=was), now=now - n * DAY)
    for store, price in others:
        db.record(dataclasses.replace(p, store=store, price=price, url=f"https://{store}.test/{p.sku}"), now=now - 3600)
    db.record(p, now=now)
    return analyze(db, p)


def test_a_phone_at_the_lowest_price_in_the_market_is_news_long_before_20_percent():
    db = DB(":memory:")
    sc = Scanner(Config(), db, {}, None)
    p = Product("vodafone", "i17", "Apple iPhone 17 512GB", 79899, "https://v.test/i17", category="mobiles", brand="apple")
    d = _fallen(db, p, 88000, others=[("btech", 86000), ("raya", 87500)])
    r = sc.reason_for(p, d, 20)
    assert r and "<b>9%</b>" in r and "أرخص سعر في السوق" in r and "8,101" in r, r                 # percent and pounds
    assert sc.reason_for(p, d, 45) is None                             # somebody who asked for very big drops only
    p = Product("jumia", "s26", "Samsung Galaxy S26 256GB", 50777, "https://j.test/s26", category="mobiles", brand="samsung")
    d = _fallen(db, p, 53900, others=[("btech", 52000)])
    assert sc.reason_for(p, d, 20).startswith("⭐ 🏆")                   # the favourite brand: from 5%
    db.record(Product("raya", "s26", "Samsung Galaxy S26 256GB", 48000, "https://r.test/s26", category="mobiles", brand="samsung"))
    assert sc.reason_for(p, analyze(db, p), 20) is None                # somebody sells it for less: not the moment
    p = Product("jumia", "a07", "Samsung Galaxy A07 64GB", 5700, "https://j.test/a07", category="mobiles", brand="samsung")
    assert sc.reason_for(p, _fallen(db, p, 6020, others=[("btech", 5900)]), 20) is None          # 320 pounds: no news


def test_a_first_fall_counts_when_two_other_stores_are_dearer():
    db = DB(":memory:")
    sc = Scanner(Config(), db, {}, None)
    p = Product("vodafone", "17w", "iPhone 17 512GB White", 79899, "https://v.test/17w", category="mobiles", brand="apple")
    d = _fallen(db, p, 98999, days=1, others=[("btech", 99999)])
    assert not d.has_history and sc.reason_for(p, d, 20) is None          # seen once before, one store to compare with
    db.record(Product("raya", "17w", "iPhone 17 512GB White", 98500, "https://r.test/17w", category="mobiles", brand="apple"))
    r = sc.reason_for(p, analyze(db, p), 20)
    assert r and "<b>19%</b>" in r and "19,100" in r, r


def test_a_price_that_jumps_around_or_was_silly_is_no_fall():
    db = DB(":memory:")
    sc = Scanner(Config(), db, {}, None)
    now = int(time.time())
    p = _prod("jumia", "smart20", "Infinix Smart 20 4G 64GB 4GB RAM", 9970, category="mobiles")
    for hours, price in ((60, 12270), (58, 26970), (50, 6970), (40, 34970), (20, 42970), (4, 24000)):
        db.record(_prod("jumia", "smart20", p.title, price, category="mobiles"), now=now - hours * 3600)
    db.record(p, now=now)
    d = analyze(db, p)
    assert d.best_drop == 0 and sc.reason_for(p, d, 20) is None           # it was 6,970 two days ago
    p = _prod("amazon", "18pm", "Apple iPhone 18 Pro Max 256GB", 112925, category="mobiles")
    d = _fallen(db, p, 179500, others=[("alsheikh", 110000), ("kimo", 115555)])
    assert d.best_drop > 30 and sc.reason_for(p, d, 20) is None           # a seller's silly price came back to the market's
    p = _prod("noon", "a06", "Samsung Galaxy A06", 9142, category="mobiles")
    assert sc.reason_for(p, _fallen(db, p, 17414), 20) is None            # which storage? nothing to compare it with
    db.record(_prod("jumia", "a06-64", "Samsung Galaxy A06 64GB", 11900, category="mobiles"))
    assert sc.reason_for(p, analyze(db, p), 20)                           # cheaper than even the smallest one elsewhere


def test_other_things_need_a_real_fall_that_saves_real_money():
    db = DB(":memory:")
    sc = Scanner(Config(), db, {}, None)

    def why(sku, title, was, price, category, **kw):
        p = _prod("jumia", sku, title, price, category=category)
        return sc.reason_other(p, _fallen(db, p, was, **kw), 20)
    assert "<b>40%</b>" in why("t1", "شاشة سامسونج 55 بوصة UA55DU7000", 20000, 12000, "تلفزيونات")
    r = why("t9", "شاشة ال جي 55 بوصة 55UA73006LA", 29999, 24999, "تلفزيونات", others=[("btech", 27500)])
    assert "<b>17%</b>" in r and "أرخص سعر في السوق" in r and "5,000" in r                        # the cheapest anywhere
    assert why("t8", "شاشة ال جي 50 بوصة 50UA73006LA", 29999, 24999, "تلفزيونات") is None         # 17%, and nobody to compare
    assert why("t2", "LC Waikiki طقم أطفال", 840, 559, "ملابس وأحذية") is None                  # 281 pounds of clothes
    assert why("t3", "بنطلون جينز رجالي", 2400, 1200, "ملابس وأحذية") is not None               # half price, 1,200 saved
    assert why("t4", "شفاط حمام 30 سم", 600, 440, "تكييفات ومراوح") is None                     # 160 pounds
    assert why("t5", "Toshiba جهاز طهي غاز 5 شعلات", 150000, 21940, "بوتاجازات وأفران") is None  # the old price was a mistake


def test_a_chat_gets_the_best_few_other_things_a_day_and_each_phone_once():
    db = DB(":memory:")
    sent = []

    async def notify(chat, p, d, reason=""):
        sent.append(p.sku)
    sc = Scanner(Config(), db, {}, notify)
    db.ensure_user(7)
    db.set_user(7, min_drop=20)
    users = db.users()
    found = []
    for n in range(6):
        p = _prod("jumia", f"tv{n}", f"شاشة ال جي {40 + n} بوصة موديل UQ{n}000", 10000, category="تلفزيونات")
        found.append((p, _fallen(db, p, 15000 + n * 1000)))
    for colour in ("Black", "Blue"):
        p = Product("jumia", colour, f"Samsung Galaxy A57 256GB 8GB RAM - {colour}", 20000, f"https://j.test/{colour}",
                    category="mobiles", brand="samsung")
        found.append((p, _fallen(db, p, 26000)))
    found.sort(key=lambda x: -sc.worth(*x))

    async def run():
        for _ in range(4):                                   # four crawls: the same prices again are no news either
            to = {}
            for p, d in found:
                await sc.handle(p, d, users, to, True)
    asyncio.run(run())
    assert sent[0] in ("Black", "Blue") and len([x for x in sent if not x.startswith("tv")]) == 1, sent
    assert [x for x in sent if x.startswith("tv")][:3] == ["tv5", "tv4", "tv3"]                 # the biggest falls first
    db2 = DB(":memory:")
    db2.ensure_user(7)
    db2.set_user(7, min_drop=20)
    for n in range(8):
        db2.record(_prod("jumia", f"x{n}", f"خلاط {n}", 900, category="أجهزة مطبخ صغيرة"))
        db2.mark_alert(7, f"jumia:x{n}", 900)
    assert db2.others_sent(7) == 8
    sent.clear()
    sc2 = Scanner(Config(), db2, {}, notify)
    p = _prod("jumia", "tvx", "شاشة ال جي 55 بوصة موديل UQ9000", 10000, category="تلفزيونات")
    asyncio.run(sc2.handle(p, _fallen(db2, p, 20000), db2.users(), {}, True))
    assert sent == []                                        # eight already today


# ---------- the crawl beside the bot ----------
def test_a_summary_goes_out_whole_and_a_night_deal_without_a_sound():
    import types
    from pricebot.bot import PriceBot
    db, sent = DB(":memory:"), []

    class FakeBot:
        async def send_message(self, chat, text, **kw):
            sent.append((text, kw.get("disable_notification")))
    b = types.SimpleNamespace(db=db, app=types.SimpleNamespace(bot=FakeBot()), PACE=PriceBot.PACE, in_worker=True)
    for name in ("deliver", "_send_now", "drain_outbox"):
        setattr(b, name, types.MethodType(getattr(PriceBot, name), b))

    async def run():
        for part in ("part 1", "part 2", "part 3"):
            await b.deliver(1, part, paced=False)            # the worker's evening summary
        await b.deliver(1, "a deal", prio=30)
        await b.deliver(1, "at night", paced=False, silent=True)
        assert sent == []                                    # the worker never sends
        b.in_worker = False
        b._next_alert_at = {"1": time.time() + 60}           # a deal went out a moment ago
        await b.drain_outbox()
    asyncio.run(run())
    assert sent == [("part 1", False), ("part 2", False), ("part 3", False), ("at night", True)]
    assert db.outbox_count(1) == 1                           # the deal waits for its turn


def test_the_bot_reads_while_the_crawl_process_writes():
    import tempfile
    path = os.path.join(tempfile.mkdtemp(dir=os.environ.get("TEMP")), "w.db")
    bot, crawl = DB(path, wal=True), DB(path, wal=True)
    crawl.record(_prod("jumia", "1", "شاشة 55 بوصة", 9000))
    crawl.con.execute("UPDATE products SET last_price=8000")                 # not committed yet
    t = time.time()
    assert bot.product("jumia:1")["last_price"] == 9000 and time.time() - t < 1
    crawl.con.commit()
    assert bot.product("jumia:1")["last_price"] == 8000
    bot.con.close()
    crawl.con.close()
    assert not os.path.exists(path + "-wal")                                 # closed: one file again (GitHub keeps only that)


def test_nothing_the_bot_does_leaves_the_database_locked():
    db = DB(":memory:")
    p = _prod("jumia", "1", "Samsung Galaxy A57 256GB", 20000, category="mobiles")
    db.record(p)
    row = db.product(p.key)
    steps = {
        "record": lambda: db.record(p), "ensure_user": lambda: db.ensure_user(5), "set_user": lambda: db.set_user(5, min_drop=10),
        "watch": lambda: db.add_watch(5, p.key, 100), "unwatch": lambda: db.remove_watch(5, p.key),
        "keyword": lambda: db.add_keyword(5, "a57"), "no keyword": lambda: db.remove_keyword(5, "a57"),
        "model": lambda: db.add_model_watch(5, row["model_key"], "A57", 1.0), "best": lambda: db.set_model_best(5, row["model_key"], 2.0),
        "no model": lambda: db.remove_model_watch(5, row["model_key"]), "hold": lambda: db.hold(5, p.key, 1, "r"),
        "held": lambda: db.take_held(), "search": lambda: db.log_search("a57", 5), "trending": lambda: db.trending(),
        "outbox": lambda: db.outbox_add(5, "x"), "chats": lambda: db.outbox_chats(int(time.time()) + 9 * 3600),
        "pop": lambda: db.outbox_pop(5), "clear": lambda: db.outbox_clear(5), "alert": lambda: db.mark_alert(5, p.key, 1),
        "sold out": lambda: db.record_sold_out(p), "out": lambda: db.mark_out_of_stock(p), "codes": lambda: db.save_codes(
            [{"store": "noon", "code": "A", "details": "10%"}]), "own codes": lambda: db.own_noon_codes(),
        "plan": lambda: db.set_store_installment("twob", None), "prune": lambda: db.prune(), "meta": lambda: db.meta_set("a", 1),
    }
    for name, step in steps.items():
        step()
        assert not db.con.in_transaction, name


def test_finished_lists_travel_from_the_worker_to_the_bot():
    import tempfile, types
    from pricebot import worker
    path = os.path.join(tempfile.mkdtemp(dir=os.environ.get("TEMP")), "l.db")

    def make():
        return types.SimpleNamespace(db=types.SimpleNamespace(path=path, stock_version=3), scanner=types.SimpleNamespace())
    w, b = make(), make()
    now = time.time()
    w.scanner._top_cache = {(None, "mobiles"): (now, 60, ["new"], 0)}
    w._week_cache, w._texts = {"a,b": (now, {"n": 1})}, {"drops": (now, "text")}
    assert worker.load_lists(b) == 0                                         # nothing yet
    worker.save_lists(w)
    b.scanner._top_cache = {(None, "mobiles"): (now - 500, 60, ["old"], 3), ("oppo", "mobiles"): (now - 500, 60, ["old"], 3)}
    assert worker.load_lists(b) == 3
    assert b.scanner._top_cache == {(None, "mobiles"): (now, 60, ["new"], 3)} and b._texts["drops"][1] == "text"
    row = DB(":memory:").con.execute("SELECT 'x' AS title, 5 AS price").fetchone()
    w._week_cache = {"a,b": (now + 1, {"new": [row]})}                       # rows of the database travel too
    worker.save_lists(w)
    assert b"pricebot.db" in worker.lists_file(path).read_bytes()            # the worker's own module has another name here
    worker.load_lists(b)
    got = b._week_cache["a,b"][1]["new"][0]
    assert got["title"] == "x" and got[1] == 5 and tuple(got.keys()) == ("title", "price")
    worker.lists_file(path).write_bytes(b"from another version")
    assert worker.load_lists(b) == 0


def test_lists_from_yesterday_are_made_again_at_the_start():
    import tempfile, types
    from pricebot import worker
    from pricebot.bot import PriceBot
    path = os.path.join(tempfile.mkdtemp(dir=os.environ.get("TEMP")), "l.db")
    made = []

    def start(hours):
        def bot():
            return types.SimpleNamespace(db=types.SimpleNamespace(path=path, stock_version=0, names=lambda: None),
                                         scanner=types.SimpleNamespace(), make_lists=make)

        async def make():
            made.append(hours)
        if hours is not None:
            before = bot()
            before.scanner._top_cache = {(None, "mobiles"): (time.time() - hours * 3600, 60, ["x"], 0)}
            worker.save_lists(before)
        now = bot()
        worker.load_lists(now)                       # before the first question
        asyncio.run(PriceBot.first_lists(now))       # ten seconds later
        return len(now.scanner.__dict__.get("_top_cache", {}))
    assert start(None) == 0 and start(1) == 1 and start(29) == 1
    assert made == [None, 29], made


def test_only_one_crawl_at_a_time():
    import tempfile
    from pricebot.worker import Lock
    path = os.path.join(tempfile.mkdtemp(dir=os.environ.get("TEMP")), "x.lock")
    a, b = Lock(path), Lock(path)
    assert a.take() and not b.take()
    a.free()
    assert b.take()
    b.free()


# ---------- the free servers ----------
def _token(value="123456:TESTTESTTESTTESTTESTTESTTESTTEST", **env):
    """BOT_TOKEN (and more) set for a test; returns the function that puts everything back."""
    env = {"BOT_TOKEN": value, "SERVERS_FROM_ENV_FILE": "0", **env}
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)

    def back():
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    return back


def test_two_copies_exchange_what_changed():
    import tempfile
    from pricebot import servers
    back, d = _token(), tempfile.mkdtemp(dir=os.environ.get("TEMP"))
    try:
        laptop, server = DB(os.path.join(d, "a.db")), DB(os.path.join(d, "b.db"))
        now = int(time.time())
        laptop.record(_prod("jumia", "old", "شاشة قديمة", 5000), now=now - 9 * DAY)
        laptop.record(_prod("jumia", "new", "شاشة جديدة", 7000), now=now - 60)
        laptop.meta_set("last_run", '{"at": 200}')
        server.meta_set("last_run", '{"at": 100}')
        server.ensure_user(9)
        server.add_watch(9, "jumia:new", 6500)
        path = servers.delta(laptop, now - 3600, True, {"from": "laptop", "at": now, "rows": 1})
        blob = servers.pack(path)
        assert b"SQLite" not in blob and len(blob) < 20000
        got = servers.unpack(blob, d)
        note = servers.take_in(server, got)
        assert note == {"from": "laptop", "at": str(now), "rows": "1"}
        assert server.product("jumia:new")["last_price"] == 7000 and server.product("jumia:old") is None
        assert server.meta_get("last_run") == '{"at": 200}' and server.meta_get("link:from") == ""
        back_path = servers.delta(server, now, rows=False)                   # people only: the watch travels, no prices
        servers.take_in(laptop, back_path)
        assert [w["key"] for w in laptop.watches(9)] == ["jumia:new"]
        try:
            servers.unseal(blob[:-9] + b"tampered=")
            assert False
        except Exception as e:
            assert type(e).__name__ == "InvalidToken"
        assert servers.pass_ok(servers.pass_note()) and not servers.pass_ok(servers.pass_note(now - 3600))
        assert not servers.pass_ok("") and not servers.pass_ok(f"{now}.x")
        for x in (laptop, server):
            x.con.close()
    finally:
        back()


def test_messages_move_to_the_next_server_and_back():
    from types import SimpleNamespace as NS
    from pricebot import servers
    back = _token(SERVERS="https://a.test, https://b.test/")
    state, real, hook = {}, servers.health, [""]
    info = NS(url="", pending_update_count=0, last_error_date=None)

    class Tg:
        async def get_webhook_info(self):
            info.url = hook[0]
            return info

        async def set_webhook(self, url, secret_token, **kw):
            assert secret_token == servers.hook_secret() and url.endswith(servers.hook_path())
            hook[0], info.last_error_date = url, None

        async def delete_webhook(self, **kw):
            hook[0] = ""

    async def health(base, *a, **k):
        return state.get(base)
    servers.health = health
    up = {"ready": True, "resting": "", "role": "main"}
    backup = {**up, "role": "backup"}

    async def run():
        ref = servers.Referee(Tg(), patience=2)
        state.update({"https://a.test": up, "https://b.test": backup})
        assert await ref.look() is up and ref.main and hook[0].startswith("https://a.test/tg/")
        state["https://a.test"] = None
        await ref.look()
        assert ref.active == "https://a.test"                                # one miss: a hiccup
        await ref.look()
        assert ref.active == "https://b.test" and not ref.main and hook[0].startswith("https://b.test/tg/")
        state["https://a.test"] = {**up, "resting": "until 24/1"}
        await ref.look()
        assert ref.active == "https://b.test"                                # it says itself that it can't
        state["https://a.test"] = up
        await ref.look()
        assert ref.main and hook[0].startswith("https://a.test/")
        info.pending_update_count, info.last_error_date = 4, time.time() - 20
        await ref.look()                                                     # says it is well, yet nothing gets through
        info.pending_update_count, info.last_error_date = 4, time.time() - 20
        await ref.look()
        assert ref.active == "https://b.test"
        state.clear()
        await ref.look()
        assert await ref.look() is None and ref.active is None
        await ref.release()
        assert hook[0] == ""
    try:
        asyncio.run(run())
        assert servers.listed() == ["https://a.test", "https://b.test"]
    finally:
        servers.health = real
        back()


def test_a_server_only_takes_what_carries_the_right_marks():
    import json, types
    from pricebot import servers
    from pricebot.server import Web
    back = _token()
    fed = []

    async def feed(u):
        fed.append(u.update_id)
    try:
        web = Web(feed)
        ask = lambda method, path, headers=None, body=b"": asyncio.run(web.answer(method, path, headers or {}, body))
        code, _, body = ask("GET", "/health")
        h = json.loads(body)
        assert code == 200 and h["ready"] is False and h["bot"] == servers.secret("who")[:12] and "TEST" not in body.decode()
        mark = {"x-telegram-bot-api-secret-token": servers.hook_secret()}
        assert ask("POST", servers.hook_path(), mark, b"{}")[0] == 503       # not up yet: Telegram tries again
        web.bot = types.SimpleNamespace(app=types.SimpleNamespace(bot=None), db=DB(":memory:"), scanner=types.SimpleNamespace(last_run={}))
        update = json.dumps({"update_id": 5}).encode()
        assert ask("POST", servers.hook_path(), {}, update)[0] == 403 and fed == []
        assert ask("POST", servers.hook_path(), mark, update)[0] == 200 and ask("POST", servers.hook_path(), mark, update)[0] == 200
        assert fed == [5]                                                    # Telegram sent it twice
        assert ask("POST", "/sync", {}, b"junk")[0] == 403 and ask("GET", "/sync")[0] == 404 and ask("POST", "/x")[0] == 404
        assert web.limit("/sync", {}) == 0 and web.limit("/sync", {"x-link": servers.pass_note()}) == servers.MAX_BODY
    finally:
        back()


def test_a_free_allowance_lasts_the_month():
    import tempfile
    from datetime import datetime, timezone
    from pathlib import Path
    from pricebot import budget
    at = lambda *a: datetime(*a, tzinfo=timezone.utc).timestamp()
    assert budget.month_of("2026-12-24", at(2027, 1, 5)) == (at(2026, 12, 24), at(2027, 1, 24))
    assert budget.month_of("2027-01-31", at(2027, 3, 1)) == (at(2027, 2, 28), at(2027, 3, 31))      # February has no 31st
    root = Path(tempfile.mkdtemp(dir=os.environ.get("TEMP")))
    (root / "memory.current").write_text("200000000")
    (root / "cpu.stat").write_text("usage_usec 1000000\nuser_usec 1")
    db, t0 = DB(":memory:"), at(2026, 12, 24, 1)
    m = budget.Meter(db, 5, "2026-12-24", root=root)
    m.tick(t0)
    (root / "cpu.stat").write_text("usage_usec 61000000\nuser_usec 1")
    spent = m.tick(t0 + 600)                                                 # ten minutes, 0.2 GB, a minute of processor
    assert abs(spent - (10 * 0.2 * 0.000231 + 0.000463 + 10 * 0.5 * 0.00000347)) < 1e-5
    assert m.state(t0 + 600) == "ok"
    db.meta_set("spent:2026-12-24", 2.0)
    assert m.state(t0 + 3 * DAY) == "save" and m.state(t0 + 20 * DAY) == "ok"
    db.meta_set("spent:2026-12-24", 4.9)
    assert m.state(t0 + 20 * DAY) == "rest" and m.until(t0) == "24/1"
    assert m.state(at(2027, 1, 25)) == "ok"                                  # a new month
    assert budget.Meter(db, 0).state() == "ok"


def test_a_server_that_was_down_at_eight_sends_the_summary_when_it_is_back():
    import types
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from pricebot.bot import PriceBot
    db, ran = DB(":memory:"), []

    def apart(kind):
        async def job(c):
            ran.append(kind)
        return job
    b = types.SimpleNamespace(db=db, _apart=apart)
    look = lambda *a: asyncio.run(PriceBot.missed_summaries(b, datetime(*a, tzinfo=ZoneInfo("Africa/Cairo"))))
    assert look(2026, 12, 25, 20, 5) == [] and look(2026, 12, 25, 11, 0) == []           # 20:00's own job is on it
    assert look(2026, 12, 25, 20, 40) == ["digest", "weekly"]                            # a Friday
    db.meta_set("digest_day", "2026-12-26")
    assert look(2026, 12, 26, 21, 0) == []


def test_a_waiting_cloud_run_does_not_keep_the_laptop_quiet():
    from pricebot import handoff
    keep = handoff.BEAT_OK_AT
    pause = {"name": "pause", "status": "waiting", "steps": []}
    try:
        handoff.BEAT_OK_AT = time.time()
        assert handoff.run_is_answering([pause]) is False
        assert handoff.run_is_answering([{**pause, "status": "completed"}, {"name": "run", "status": "in_progress", "steps": []}]) is True
        handoff.BEAT_OK_AT = 0
        assert handoff.run_is_answering([pause]) is True                     # it can't know the laptop is on
    finally:
        handoff.BEAT_OK_AT = keep


def test_a_backup_server_answers_a_link_from_memory():
    from pricebot.stores import Jumia, StoreBlocked
    db = DB(":memory:")
    store = Jumia(None, "x")
    sc = Scanner(Config(), db, {"jumia": store}, None)
    sc.offline = True
    url = "https://www.jumia.com.eg/ar/thing-123.html"
    db.record(Product("jumia", "1", "خلاط براون 600 وات", 1500, url), now=int(time.time()) - 2 * DAY)
    p, d = asyncio.run(sc.check_product(url))
    assert p.price == 1500
    try:
        asyncio.run(sc.check_product("https://www.jumia.com.eg/ar/other-9.html"))
        assert False
    except StoreBlocked:
        pass


def test_the_names_in_memory_find_what_the_file_finds():
    import tempfile
    from pricebot import sync
    folder = tempfile.mkdtemp(dir=os.environ.get("TEMP"))
    db, now = DB(os.path.join(folder, "n.db"), wal=True), int(time.time())
    asked = ["غسالة", "غسالة توشيبا", "خلاط", "washing machine", "ثلاجة", "زعانف", "Samsung Galaxy A57", "مكنسة"]
    add = lambda sku, title, ago=60, cat="غسالات": db.record(_prod("jumia", sku, title, 1000 + len(title), category=cat), now=now - ago)

    def same(step):
        db.NAMES_FROM = 0
        assert db.names() is not None, step
        mine = {q: sorted(r["key"] for r in db.search(q)) for q in asked}
        db.NAMES_FROM = 10 ** 9
        assert db.names() is None and mine == {q: sorted(r["key"] for r in db.search(q)) for q in asked}, step
        return mine
    add("1", "غسالة توشيبا 10 كيلو انفرتر", ago=3600)
    add("2", "LG Washing Machine 9 Kg", ago=3000)
    add("3", "خلاط براون 600 وات", ago=5 * DAY, cat="أجهزة مطبخ صغيرة")               # not seen for five days: not on offer
    add("4", "SPURT Silicon Swimming Fins", cat="رياضة وألعاب أطفال")
    db.NAMES_FROM = 0
    db.load_names()
    assert same("loaded")["غسالة"] == ["jumia:1", "jumia:2"]
    add("5", "ثلاجة شارب 16 قدم", ago=0, cat="ثلاجات وديب فريزر")
    add("2", "LG Dryer 9 Kg", ago=0)                                                 # the page has another name now
    found = same("seen since")
    assert found["ثلاجة"] == ["jumia:5"] and found["غسالة"] == ["jumia:1"]
    db.con.execute("DELETE FROM products WHERE key='jumia:1'")
    db.con.commit()
    assert same("deleted")["غسالة"] == []
    other = DB(os.path.join(folder, "o.db"))                                          # from the cloud: read an hour ago
    other.record(_prod("noon", "9", "مكنسة هوفر 2000 وات", 3000, category="مكانس وتنظيف"), now=now - 3600)
    other.con.close()
    sync.merge_into(db, os.path.join(folder, "o.db"))
    db.NAMES_FROM = 0
    if db.names() is None:                                                           # a thread reads them again
        t = time.time()
        while (db.names() is None) and time.time() - t < 5:
            time.sleep(0.02)
    assert same("merged")["مكنسة"] == ["noon:9"]
    db.NAMES_FROM = 0
    for n in range(60):                                                              # a crawl, looked at sixty times
        db.record(_prod("raya", f"w{n}", f"غسالة وايت ويل {n} كيلو", 9000 + n, category="غسالات"), now=now + n * 8)
        db.names()
    assert len(db.names().batches) <= 41 and len(same("many small batches")["غسالة"]) == 60
    db.con.close()


def test_shopify_stores_are_read_slowly_after_a_day_off():
    from pricebot.stores import dream2000 as d
    keep = d._last_shopify[0], d._slow_left[0], d.asyncio.sleep
    waits = []

    async def sleep(s):
        waits.append(round(s))
        d._last_shopify[0] -= s                                # as if that long had passed

    class Client:
        async def get(self, url, **kw):
            import httpx
            return httpx.Response(200, text="{}", request=httpx.Request("GET", url))
    try:
        d.asyncio.sleep = sleep
        store = d.Dream2000(Client(), "x")
        store.min_delay = store.max_delay = 0
        d._last_shopify[0] = 0.0
        d.slow_start(time.time() - 3600)
        assert d._slow_left[0] == 0                            # read an hour ago: the usual pace
        d.slow_start(time.time() - 30 * 3600)

        async def run():
            for _ in range(d.SLOW_FIRST + 3):
                await store._get("https://x.test/")
        asyncio.run(run())
        assert waits[:d.SLOW_FIRST - 1] == [25] * (d.SLOW_FIRST - 1) and waits[-3:] == [12] * 3, waits
    finally:
        d._last_shopify[0], d._slow_left[0], d.asyncio.sleep = keep


def test_the_words_for_spelling_come_with_the_names():
    """The first question with a typo used to wait seconds for the shops' words: now they are read with the names."""
    import tempfile
    path, now = os.path.join(tempfile.mkdtemp(dir=os.environ.get("TEMP")), "w.db"), int(time.time())
    db = DB(path)
    for i in range(20):
        db.record(_prod("jumia", f"a{i}", f"خلاط سامسونج ابيض {i}", 900 + i, category="أخرى"), now=now - 60)
        db.record(_prod("jumia", f"b{i}", f"غسالة اتوماتيك توشيبا {i}", 9000 + i, category="غسالات"), now=now - 60)
    typos = ["سامسنج ابيض", "غسالة اتوماتك", "سامسونج"]
    slow = [db.corrected(q) for q in typos]                          # nothing in memory yet: from the file
    assert slow == ["سامسونج ابيض", "غساله اتوماتيك", None], slow
    db.con.close()
    db = DB(path)
    assert db.load_names() == 40
    db.con.close()                                                   # from here on the file can't be asked
    assert [db.corrected(q) for q in typos] == slow
    db = DB(path)                                                    # searched for two weeks, but only this week's words count
    db.con.execute("UPDATE products SET last_seen=? WHERE key LIKE 'jumia:b%'", (now - 9 * DAY,))
    db.con.commit()
    assert db.load_names() == 40 and "توشيبا" not in " ".join(db._names.texts(now - 7 * DAY))
    assert db.corrected("غسالة اتوماتك") is None and db.corrected("سامسنج ابيض") == slow[0]


def test_somebody_new_gets_every_store_at_once():
    """The live database was made when there were three stores: people who joined saw only those until a restart."""
    import sqlite3, tempfile
    from pricebot.db import ALL_STORES
    path = os.path.join(tempfile.mkdtemp(dir=os.environ.get("TEMP")), "u.db")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (chat_id INTEGER PRIMARY KEY, stores TEXT DEFAULT 'amazon,jumia,noon', "
                "min_drop INTEGER DEFAULT 20, paused INTEGER DEFAULT 0, joined INTEGER)")
    con.commit()
    con.close()
    db = DB(path)
    assert db.ensure_user(5)["stores"] == ALL_STORES
    db.set_user(5, stores="jumia")
    assert db.ensure_user(5)["stores"] == "jumia"                    # their own choice stays


def test_a_store_that_refuses_this_copy_is_left_to_the_others():
    """'crawled:' travels to the laptop, the server and GitHub: marked by a copy the store refuses, nobody read it."""
    from pricebot.stores import StoreBlocked
    db, cfg = DB(":memory:"), Config()
    cfg.plan, cfg.channel_id = {"amazon": {"always": [("x", 1)], "rotate": []}}, ""

    async def notify(*a):
        return True
    store = FakeStore()
    store.min_interval, asked = 3 * 3600, []

    async def refuses(target, pages):
        asked.append(target)
        store.blocked_until = time.time() + 3 * 3600
        raise StoreBlocked("x")
    works = store.crawl
    store.crawl = refuses
    sc = Scanner(cfg, db, {"amazon": store}, notify)
    mark = lambda: float(db.meta_get("crawled:amazon", "0"))
    asyncio.run(sc.crawl_all())
    assert asked == ["x"] and mark() == 0                            # refused: the other copies may read it
    asyncio.run(sc.crawl_all())
    assert asked == ["x"] and mark() == 0                            # and this one waits for the pause to end
    store.crawl, store.blocked_until = works, 0
    db.meta_set("blocked:amazon", 0)
    db.meta_set("asked:amazon", time.time() - 4 * 3600)
    asyncio.run(sc.crawl_all())
    first = mark()
    assert first > 0                                                 # read: the others needn't
    asyncio.run(sc.crawl_all())
    assert mark() == first                                           # nor this one, for three hours
    db.meta_set("asked:amazon", 0)
    asyncio.run(sc.crawl_all())
    assert mark() == first                                           # read by another copy: the same


def test_a_new_server_starts_from_the_shared_copy_without_its_quarrels():
    import json, tempfile, threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from pricebot import sync, worker
    folder = tempfile.mkdtemp(dir=os.environ.get("TEMP"))
    back = _token(BOOT_REPO="", BOOT_URL="http://127.0.0.1", NO_PROXY="127.0.0.1")
    old = DB(os.path.join(folder, "laptop.db"))
    old.record(_prod("kimo", "1", "سماعة", 900, category="أخرى"))
    old.ensure_user(5)
    for k, v in {"blocked:kimo": time.time() + 9999, "blockstreak:kimo": 2, "asked:kimo": time.time(), "health:kimo": "{}",
                 "crawled:raya": 123}.items():
        old.meta_set(k, v)
    old.con.close()
    sealed = sync.seal_file(os.path.join(folder, "laptop.db"))

    class Files(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"saved_at": time.time()}).encode() if self.path.endswith("stamp.json") else sealed
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    web = ThreadingHTTPServer(("127.0.0.1", 0), Files)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    try:
        os.environ["BOOT_URL"] = f"http://127.0.0.1:{web.server_port}"
        path = os.path.join(folder, "server", "pricebot.db")
        assert worker.boot(path)
        db = DB(path)
        assert db.stats()["products"] == 1 and db.user(5) is not None and db.meta_get("crawled:raya") == "123"
        assert not db.con.execute("SELECT key FROM meta WHERE key LIKE 'blocked:%' OR key LIKE 'blockstreak:%' "
                                  "OR key LIKE 'asked:%' OR key LIKE 'health:%'").fetchall()
    finally:
        web.shutdown()
        back()


def test_programs_started_by_the_worker_dont_wait_for_its_stdin():
    """The first live crawl in its own process hung in "git ls-remote": on Windows a program whose stdin is being read
    by somebody doesn't even start. And the worker still has to notice that the bot is gone."""
    import subprocess, sys
    code = ("import subprocess, sys, time; from pricebot.worker import _stop_with_parent; _stop_with_parent(); time.sleep(0.3); "
            "r = subprocess.run([sys.executable, '-c', 'import sys; print(len(sys.stdin.read()))'], capture_output=True, text=True, "
            "timeout=15); print('child', r.stdout.strip(), flush=True); time.sleep(30); print('still here', flush=True)")
    p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        assert p.stdout.readline().strip() == "child 0"
        t = time.time()
        p.stdin.close()                                     # the bot stops
        assert p.wait(10) == 0 and time.time() - t < 10 and p.stdout.read() == ""
    finally:
        p.kill()


def test_a_git_command_that_hangs_is_left_in_time():
    """git.exe on Windows is two programs: after stopping the first, subprocess.run() waited for the second for ever."""
    import subprocess, sys
    from pricebot import sync
    nap = "import time; time.sleep(20)"
    two = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {nap!r}]).wait()"
    t = time.time()
    try:
        sync._run([sys.executable, "-c", two], timeout=1.5)
        raise AssertionError("no timeout")
    except subprocess.TimeoutExpired:
        assert time.time() - t < 10
    r = sync._run([sys.executable, "-c", "print('ok')"])
    assert r.returncode == 0 and r.stdout.strip() == "ok"


def test_the_cheapest_price_is_for_a_phone_ready_to_use():
    """"أرخص سعر 64,250" for an iPhone 17 Pro Max was one with its tax still to be paid, and the cheapest taxed one
    (88,900 at the same store) wasn't in the answer. A renewed phone led the same way."""
    import re, tempfile
    from pricebot.messages import price_text, ready_first
    from pricebot.verify import is_used, product_key
    assert is_used("RENEWED آيفون 13 مجدد", "mobiles") and is_used("لابتوب مُجدد", "لابتوب وكمبيوتر")
    assert is_used("Canon EOS 2000D (Used)", "كاميرات") and is_used("Galax RTX 3050 - Used Like New")
    assert not is_used("سيروم هيالو (إصدار مجدد)", "تجميل وعناية") and not is_used("ايفون 13 غير مستعمل", "mobiles")
    assert not is_used("Stand used for phones", "أخرى")
    assert product_key("apple", "RENEWED آيفون 13 مجدد 128 جيجابايت", "mobiles") == "apple|iphone13|128|used"
    db = DB(os.path.join(tempfile.mkdtemp(dir=os.environ.get("TEMP")), "x.db"))
    name = "ايفون 17 برو ماكس - {} / 256 جيجابايت / {}"
    for i, (store, title, price) in enumerate([
            ("alsheikh", name.format("غير مدفوع الضريبة", "برتقالي"), 64250), ("alsheikh", name.format("غير مدفوع الضريبة", "ازرق"), 66000),
            ("alsheikh", name.format("مدفوع الضريبة", "برتقالي"), 88900), ("jumia", "Apple iPhone 17 Pro Max 256GB", 93300),
            ("jumia", "RENEWED Apple iPhone 17 Pro Max 256GB", 70000), ("kimo", name.format("غير مدفوع الضريبة", "فضي"), 65000)]):
        db.record(_prod(store, f"p{i}", title, price))
    rows = ready_first(db.search("ايفون 17 برو ماكس"))
    text = re.sub("<[^>]+>", "", price_text("ايفون 17 برو ماكس", rows, {}, {}))
    assert "أرخص سعر: 88,900 ج.م في Alsheikh" in text, text
    assert "نسخة ضريبتها مش مدفوعة: 64,250 ج.م في Alsheikh" in text and "مجدد أو مستعمل: 70,000 ج.م في Jumia" in text
    shops = text.split("أرخص المتاجر:")[1]
    assert "Alsheikh — 88,900" in shops and "Jumia — 93,300" in shops                 # each store's own ready one
    assert "Kimo Store — 65,000 ج.م · 🧾 ضريبة مش مدفوعة" in shops                     # it has nothing else
    # nothing but such ones: the cheapest of them, said plainly
    only = [r for r in rows if r["tax"] == "unpaid"]
    assert ready_first(only) == only and "64,250 ج.م في Alsheikh (🧾 الضريبة مش مدفوعة)" in re.sub(
        "<[^>]+>", "", price_text("x", only, {}, {}))
    mixed = [rows[0], {**dict(rows[1]), "model_key": "apple|iphone16|128"}]
    assert ready_first(mixed) == mixed                                                 # different phones: by price


def test_a_budget_answer_names_each_choice_once():
    """Three lines of "Samsung Galaxy S26 · Noon": the store's listings don't say their storage."""
    import tempfile
    db = DB(os.path.join(tempfile.mkdtemp(dir=os.environ.get("TEMP")), "x.db"))
    for i, price in enumerate((49999, 49999, 49499)):
        db.record(_prod("noon", f"n{i}", "Samsung Galaxy S26", price))
    db.record(_prod("jumia", "j", "Samsung Galaxy S26", 49800))
    section, models = db.budget_search("موبايل", None, 50000)
    got = sorted((m["row"]["store"], m["row"]["last_price"]) for m in models)
    assert got == [("jumia", 49800), ("noon", 49499)], got


def _shop_with(items, age=None):
    """A database holding (store, title, price[, category]); age: {title: hours since it was seen}."""
    import tempfile
    db = DB(os.path.join(tempfile.mkdtemp(dir=os.environ.get("TEMP")), "x.db"))
    for i, it in enumerate(items):
        db.record(_prod(it[0], f"e{i}", it[1], it[2], category=it[3] if len(it) > 3 else None))
    for title, hours in (age or {}).items():
        db.con.execute("UPDATE products SET last_seen=last_seen-? WHERE title=?", (int(hours * 3600), title))
    db.con.commit()
    return db


def test_a_phone_name_brings_that_phone_only():
    """"اس 26" is the S26, "اس 26 اف اي" the S26 FE: however it is typed, and never another version."""
    db = _shop_with([("noon", "Samsung Galaxy S26 256GB", 49499, "mobiles"), ("jumia", "Samsung جلاكسي S26 5G سعة 256 جيجابايت", 46280, "mobiles"),
                     ("raya", "سامسونج جالكسي S26 FE 256 جيجا", 38999, "mobiles"), ("noon", "Samsung Galaxy S26 Ultra 256GB", 70999, "mobiles"),
                     ("noon", "Samsung Galaxy S26 Plus 256GB", 60999, "mobiles"), ("jumia", "جراب سامسونج S26", 99),
                     ("noon", "Samsung Galaxy A17 128GB 4G", 9000, "mobiles"), ("noon", "Samsung Galaxy A17 5G 128GB", 15000, "mobiles"),
                     ("vodafone", "باقة PanzerGlass 3 في 1 مع حامل ايفون 2025 6.3 17", 2999), ("noon", "Apple iPhone 17 256GB", 70777, "mobiles")])
    first = lambda q: [r["last_price"] for r in db.search(q)]
    for q in ("اس 26", "s26", "S 26", "سامسونج اس 26", "galaxy s26", "جالكسي اس26", "سامسونج s26 256"):
        assert first(q) == [46280, 49499], (q, first(q))
    for q in ("اس 26 اف اي", "s26 fe", "s26fe", "سامسونج اس 26 اف اي", "اس26 اف اي 256"):
        assert first(q) == [38999], (q, first(q))
    for q in ("اس 26 الترا", "s26 ultra", "s26ultra"):
        assert first(q) == [70999], (q, first(q))
    assert first("s26 plus") == first("اس 26 بلس") == [60999]
    assert first("a17 5g") == [15000] and first("a17 4g") == [9000]
    assert first("ايفون 20") == []                                    # no such phone, and "2025" isn't one


def test_a_gadget_name_brings_that_gadget_only():
    from pricebot.exact import missing
    db = _shop_with([
        ("noon", "Samsung Galaxy Buds4", 6892), ("noon", "Samsung Galaxy Buds4 Pro", 9467), ("jumia", "سماعة بودز مع 4 ميكروفونات", 300),
        ("noon", "Samsung Galaxy Tab S10 FE", 35476), ("noon", "Samsung Galaxy Tab S10 FE Plus", 33550),
        ("noon", "Samsung Galaxy Tab S11", 48969), ("alsheikh", "هواوي ميت باد SE - مقاس 11 بوصة", 12999),
        ("noon", "Xiaomi Redmi Watch 5", 5699), ("orange", "Redmi Watch 5 Active BHR8784GL", 1499),
        ("alsheikh", "ابل ايربودز 4 - بضمان محلي Apple", 6600), ("jumia", "SKINARMA AirPods 4 Case", 900), ("jumia", "سماعة ايربودز 4 شبه أصلية", 346),
        ("noon", "Sony PlayStation 5 Slim Digital Edition", 50489), ("jumia", "Bandai Namco وان بيس أوديسي - بلايستيشن 5", 1695),
        ("jumia", "Sony دراع تحكم بلايستيشن 5 - كروما بيرل", 5529), ("jumia", "Nintendo Switch جهاز سويتش 2", 32499),
        ("kimo", "Hikvision Unmanaged Desktop Switch 8 Ports", 425), ("alsheikh", "ساعة ابل الترا 4 تيتانيوم 49 ملم - Ocean Band", 41999),
        ("twob", "كاميرا انستا 360 X5 Standard", 33599)])
    for q, want in (("بودز 4", 6892), ("galaxy buds 4", 6892), ("بودز 4 برو", 9467), ("تاب s10 fe", 35476), ("تاب s10 fe plus", 33550),
                    ("تاب s11", 48969), ("ريدمي واتش 5", 5699), ("redmi watch 5 active", 1499), ("ايربودز 4", 6600), ("ps5", 50489),
                    ("بلايستيشن 5", 50489), ("سوني 5", 50489), ("دراع ps5", 5529), ("سويتش 2", 32499), ("ابل ووتش الترا 4", 41999),
                    ("انستا360 x5", 33599), ("insta360 x5", 33599)):
        assert [r["last_price"] for r in db.search(q)] == [want], (q, [(r["title"], r["last_price"]) for r in db.search(q)])
    rows = db.search("تاب s12")                                       # nobody sells it: the nearest, and the answer says so
    assert rows and rows[0]["title"] == "Samsung Galaxy Tab S11" and missing("تاب s12", rows)
    assert not missing("تاب s11", db.search("تاب s11"))


def test_short_names_and_sizes_are_whole():
    from pricebot.catalog import _has, matches, query_terms
    assert not _has("ميت باد مقاس 11", "اس 11") and _has("سامسونج اس 11", "اس 11") and not _has("ايفون 2025", "ايفون 20")
    assert matches("TP-Link راوتر AX3000", query_terms("راوتر tp-link ax"))
    assert not matches("تلفزيون ال جي مقاس 55/65 بوصة", query_terms("شاشة ال جي 65"))
    assert matches("تلفزيون ال جي مقاس 65 بوصة", query_terms("شاشة ال جي 65"))


def test_a_price_nobody_saw_today_does_not_lead():
    import re
    from pricebot.messages import price_text, ready_first
    db = _shop_with([("jumia", "Samsung Galaxy S26 256GB", 45000, "mobiles"), ("noon", "Samsung Galaxy S26 256GB Black", 49499, "mobiles"),
                     ("raya", "Samsung Galaxy S26 512GB", 60000, "mobiles")], {"Samsung Galaxy S26 256GB": 40})
    rows = ready_first(db.search("s26"))
    text = re.sub("<[^>]+>", "", price_text("s26", rows, {}, {}))
    assert "أرخص سعر: 49,499 ج.م في Noon" in text and "كان بـ 45,000 ج.م في Jumia" in text and "اتأكد" in text, text
    assert "256 جيجا 49,499 ج.م · 512 جيجا 60,000 ج.م" in text, text
    db.con.execute("UPDATE products SET last_seen=last_seen-100000")             # the laptop was off: all are as old
    db.con.execute("UPDATE products SET last_seen=(SELECT max(last_seen) FROM products)")
    assert ready_first(db.search("s26"))[0]["last_price"] == 45000


def test_a_cover_is_for_the_phone_named_and_a_washer_washes_clothes():
    db = _shop_with([("jumia", "جراب شفاف لهاتف Samsung Galaxy S26 Ultra", 114), ("jumia", "جراب سامسونج جالاكسي S26 سيليكون", 231),
                     ("jumia", "جراب لهاتف iPhone 17 Pro Max", 135), ("jumia", "جراب لهاتف iPhone 17 شفاف", 180), ("kimo", "Cover iPhone 17 Air", 90), ("jumia", "واقي شاشة لهاتف iPhone 17 زجاج مقوى", 75),
                     ("jumia", "غسالة فرش المكياج", 261), ("jumia", "مسحوق غسالة 1 كجم", 1010), ("raya", "غسالة ملابس توشيبا 8 كيلو", 15999),
                     ("raya", "غسالة زانوسي 7 كيلو", 14999), ("btech", "غسالة ال جي 9 كيلو", 21999)])
    first = lambda q: [r["last_price"] for r in db.search(q)]
    assert first("جراب s26") == [231] and first("جراب s26 ultra") == [114], (first("جراب s26"), first("جراب s26 ultra"))
    assert first("جراب ايفون 17") == [180] and first("جراب ايفون 17 برو ماكس") == [135]
    assert first("اسكرينة ايفون 17") == [75]
    assert first("غسالة") == [14999, 15999, 21999], first("غسالة")


def _shop(*things):
    db = DB(":memory:")
    for i, (title, price, *cat) in enumerate(things):
        db.record(_prod("jumia", f"i{i}", title, price, category=cat[0] if cat else None))
    return lambda q: [int(r["sku"][1:]) for r in db.search(q)], db


def test_a_screen_protector_is_not_a_cover_and_is_for_that_very_phone():
    ask, db = _shop(("جراب سيليكون لموبايل سامسونج جالاكسي A57 شفاف", 90), ("واقي شاشة زجاجي ضد الكسر لهاتف سامسونج A57 - شفاف", 150),
                    ("واقي عدسة الكاميرا سامسونج A57 / A37 / A36", 80), ("Samsung Galaxy A57 5G 256GB", 21000, "mobiles"),
                    ("واقي شاشة زجاجي لهاتف سامسونج S26 الترا", 200), ("واقي شاشة زجاجي لهاتف سامسونج S26", 220),
                    ("شاشة حماية من الزجاج لموبايل ايفون 13/13 برو/14", 60), ("زجاج حماية لعدسات كاميرا هاتف ايفون 13", 40))
    for q in ("اسكرينة a57", "سكرينة سامسونج a57", "واقي شاشة a57", "اسكرينه لموبايل a57"):
        assert ask(q) == [1], q
    assert ask("جراب a57") == [0]
    assert ask("عدسة كاميرا a36") == [2]                          # one title, three phones
    assert ask("اسكرينة s26") == [5] and ask("اسكرينة s26 الترا") == [4]
    assert ask("اسكرينة ايفون 13") == [6] and ask("اسكرينة ايفون 14") == [6]
    assert ask("اسكرينة a16") == []


def test_nobody_sells_one_for_that_phone_says_so():
    from pricebot import addons
    ask, db = _shop(("جراب سيليكون لموبايل سامسونج جالاكسي A57 شفاف", 90), ("Samsung Galaxy A57 5G 256GB", 21000, "mobiles"),
                    ("راس شاحن سامسونج 25 وات تايب سي", 220), ("شاحن شاومي 33 وات", 180))
    assert ask("بطارية a57") == [] and addons.nobody("بطارية a57", db)           # not the phone itself
    assert ask("شاحن a57") == [2]                                              # the maker's own, and the answer says why
    assert addons.note("شاحن a57", db.search("شاحن a57"), db).startswith("ℹ")
    assert addons.note("جراب a57", db.search("جراب a57"), db) == ""


def test_inches_and_watts_are_not_a_phone():
    from pricebot import addons
    ask, db = _shop(("شاشة تلفزيون سامسونج 32 بوصة LED", 8500), ("شاشة سامسونج S32 مقاس 27 بوصة", 5600), ("تلفزيون سامسونج 55 بوصة 4K", 20000),
                    ("زجاجة ماء بغطاء مانع للتسرب 400 مل", 125), ("جراب لموبايل هونر 400 شفاف", 170), ("Honor 400 5G 256GB", 20000, "mobiles"))
    for q in ("شاشة سامسونج 55", "شاشة شاومي 43", "شاحن سامسونج 25", "كابل سامسونج 60 وات"):
        assert addons.wanted(q, db) is None, q
    assert ask("شاشة سامسونج 55") == [2]
    assert ask("شاشة سامسونج 32") == [0]                          # the 27 inch one is only called S32
    assert ask("جراب هونر 400") == [4]                            # not the 400 ml bottle


def test_a_product_says_what_it_is_for():
    from pricebot.clear import goes_with, tidy
    from pricebot.messages import named, what_is
    j = "https://www.jumia.com.eg/ar/"
    vr, link = "915 Generation طقم أغطية عيون VR من 915 جينيريشن - 3 قطع", j + "915-generation-3pcs-eye-mask-cover-kit-for-oculus-quest-vr-headset-79643522.html"
    assert tidy(vr) == "طقم أغطية عيون VR - 3 قطع" and "915" not in named(vr)
    assert "لنظارة الواقع الافتراضي Oculus Quest (مش النظارة نفسها)" in what_is(vr, "أخرى", url=link)
    assert goes_with("تيل فرامل خلفية للسيارة - مصنوعة في كوريا", j + "generic-rear-brake-pads-for-chery-speranza-516-made-in-korea-1234567.html") == "مناسب لعربية Chery Speranza 516"
    # said already, for everything, for people, or about the product and not the car: no line
    for title, slug in (("غطاء مراية لسيارة هيونداي فيرنا", "mirror-cover-for-hyundai-verna"), ("غطاء مراية السيارة متوافق مع لوجان", "mirror-cover-for-skoda-a7"),
                        ("حامل هاتف مكتبي", "generic-phone-holder-for-iphone-samsung"), ("زينة معلقة للسيارة", "duck-for-jeep-mirror-cute"),
                        ("حزام جلد طبيعي", "generic-leather-belt-for-men"), ("كرسي", "cover-for-seat")):
        assert goes_with(title, j + slug + "-1234567.html") is None, title
    assert goes_with("تيل فرامل", "https://www.noon.com/pads-for-chery-tiggo/p") is None and tidy("Solo جوارب") == "Solo جوارب"
    assert "جراب موبايل" in what_is("Nillkin for Samsung Galaxy A34 5G Frosted Shield Phone Case Protective Case") and "إكسسوار" not in what_is("Nillkin for Samsung Galaxy A34 5G Frosted Shield Phone Case Protective Case")


def test_the_public_channel_gets_only_clear_deals():
    from pricebot.bot import PriceBot
    db, cfg, sent = DB(":memory:"), Config(), []
    cfg.crawl, cfg.channel_id, cfg.webapp_url = [("amazon", "x", 1)], "@deals", "https://x.github.io/a/"
    cfg.favorite_brands = []

    async def notify(chat, p, d, reason):
        sent.append((chat, p.key, reason))

    store = FakeStore()
    sc = Scanner(cfg, db, {"amazon": store}, notify)

    async def run():
        now = int(time.time())
        for i in range(3):
            db.record(store._p(), now - (3 - i) * DAY)
        await sc.crawl_all()
        assert sent == []
        store.price *= 0.7
        await sc.crawl_all()
        assert [c for c, *_ in sent] == ["@deals"] and sent[0][2]         # with its reason
        await sc.crawl_all()
        assert len(sent) == 1
        p = store._p()
        p.category = "أخرى"                                                # a VR mask is for nobody in particular
        assert not await sc.to_channel(p, type("D", (), {"tax": None})(), True)
        db.con.execute("DELETE FROM alerts")
        p = store._p()
        for i in range(sc.CHANNEL_PER_DAY):
            db.mark_alert("@deals", f"k{i}", 1)
        assert not await sc.to_channel(p, type("D", (), {"tax": None})(), True, shouts="🔥")
    asyncio.run(run())
    b = PriceBot.__new__(PriceBot)
    b.db, b.cfg, b.stores = db, cfg, {"amazon": type("S", (), {"affiliate_url": lambda self, p: "https://www.amazon.eg/dp/X?tag=t-21"})()}
    buttons = [x for row in b.channel_keyboard(store._p()).inline_keyboard for x in row]
    assert all(x.url and not x.callback_data for x in buttons) and any(x.url.endswith("?start=search") for x in buttons)


def test_each_bank_keeps_its_own_lengths():
    """Orange gives Banque Misr 24 months only and CIB 6 to 24: "or 12 months" was offered to a Banque Misr card."""
    from pricebot import installments as I
    from pricebot.stores.orange import zero_lengths, _plan
    bank = lambda name, *months: {"Title": name, "Durations": [{"Months": m, "AdminFees": 0, "Interest": 0} for m in months]}
    L = zero_lengths({"b": [bank("CIB", 24, 12, 18, 6), bank("Banque Misr", 24), bank("National Bank of Egypt", 6)]})
    plan = I.decode(I.encode(_plan({"InstallmentPrice": {"Price": 2125, "Month": 24}}, 51000, L)))
    assert I.lengths_of(plan, "CIB") == (6, 12, 18, 24) and I.lengths_of(plan, "بنك مصر") == (24,) and I.lengths_of(plan, "QNB") == ()
    assert "المدد المتاحة" not in I.line(plan, 51000, bank="بنك مصر")
    assert "المدد المتاحة مع CIB: 6 شهور = 8,500 · 12 شهر = 4,250 · 18 شهر = 2,833 · 24 شهر = 2,125" in I.line(plan, 51000, bank="CIB")
    short = I.decode(I.encode(_plan({"InstallmentPrice": {"Price": 1000, "Month": 12}}, 12000, L)))
    assert I.bank_months(short, "بنك مصر") is None and I.bank_months(short, "CIB") == 12    # 24 only: not on a 12-month item
    assert I.lengths_of(I.decode("بنك مصر|24|6,24|بنك مصر:24;CIB:24"), "بنك مصر") == (24,)   # a record of the old kind
    db = DB(":memory:")
    db.record(_prod("jumia", "1", "Samsung Galaxy A57 256GB", 30000, category="mobiles"))
    db.record(_prod("jumia", "2", "Nokia 105", 450, category="mobiles"))
    rows = {r["key"]: r for r in db.con.execute("SELECT * FROM products")}
    db.set_store_installment("jumia", plan)
    assert I.lengths_of(db.installment(rows["jumia:1"]), "CIB") == (6, 12, 18, 24) and db.installment(rows["jumia:2"]) is None


def test_a_company_is_not_a_bank_card():
    """فاليو at one store was the answer to "with my Banque Misr card", above the store that takes the card."""
    from pricebot import installments as I
    db = DB(":memory:")
    for store, inst in (("dream2000", "فاليو|3"), ("vodafone", "فودافون|12"), ("mobilaty", "بنك مصر|12|6,12"),
                        ("orange", "بنك مصر|24|6,24|بنك مصر:24;فاليو:6")):
        p = _prod(store, "1", "Samsung Galaxy A57 256GB", 30000, category="mobiles")
        p.installment = inst
        db.record(p)
    got = lambda bank: {r["store"]: db.card_months(r, bank) for r in db.con.execute("SELECT * FROM products")}
    assert got("بنك مصر") == {"dream2000": None, "vodafone": 12, "mobilaty": 12, "orange": 24}
    assert got("QNB") == {"dream2000": None, "vodafone": 12, "mobilaty": None, "orange": None}
    assert got(None)["dream2000"] == 3 and not set(I.BANKS) & (set(I.COMPANIES) | set(I.OTHER_BANKS))
    assert set(I.NAMES.values()) <= set(I.BANKS) | set(I.OTHER_BANKS) | set(I.COMPANIES)


def test_raya_banks_and_old_plans():
    """CIB's "12 months 0%" at Raya is on a price 25% dearer, so only the National Bank's 6 months count, for a week."""
    from pricebot.stores import raya as R
    assert R.checked_plan(29999, now=R.CHECKED_AT + 86400) == ("البنك الأهلي", 6, (6,), ())
    assert R.checked_plan(3000, now=R.CHECKED_AT + 86400) is None and R.checked_plan(29999, now=R.CHECKED_AT + 8 * 86400) is None
    assert R.sold_by_raya({"seller": {"firstname": "Rayashop", "lastname": "Mobile"}})
    assert not R.sold_by_raya({"seller": {"firstname": "Other"}}) and not R.sold_by_raya({})
    db = DB(":memory:")
    p = _prod("vodafone", "1", "Samsung Galaxy A57 256GB", 30000, category="mobiles")
    p.installment = "الإمارات دبي الوطني|24"
    db.record(p)
    row = lambda: db.con.execute("SELECT * FROM products").fetchone()
    assert db.installment(row())[1] == 24
    db.con.execute("UPDATE products SET last_seen=last_seen-4*86400")
    assert db.installment(row()) is None                    # an offer nobody read for 3 days may have ended


def test_plans_the_bot_reads_itself():
    """Vodafone's and Raya's tables as their pages show them, and Tradeline's list: every 6 hours, no hand-read copy."""
    import json
    from pricebot import installments as I
    from pricebot.stores import raya as R, vodafone as V
    zero, a = "0.0% فائدة -0.0% مصاريف إدارية لمرة واحدة", "https://x/api/asset/content/"
    groups = [{"kind": "banks", "logo": a + "MISR-2.png?c=1", "name": "", "plans": [
                  ["6 أشهر", zero, "7,150 جنيه"], ["18 أشهر", zero, "2,383.33 جنيه"],
                  ["24 أشهر", "0.0% فائدة -21.5% مصاريف إدارية لمرة واحدة", "1,787.5 جنيه"]]},
              {"kind": "banks", "logo": a + "NBD2-2.png?c=1", "name": "", "plans": [["12 أشهر", zero, "3,575 جنيه"]]},
              {"kind": "banks", "logo": a + "NBE_logo.png", "name": "", "plans": [["6 أشهر", "7.0% فائدة -0.0% مصاريف إدارية", "7,650.5 جنيه"]]},
              {"kind": "bnpl", "logo": a + "contact%20now-1.png", "name": "", "plans": [["9 أشهر", zero, "4,766.67 جنيه"]]},
              {"kind": "bnpl", "logo": a + "image%20(7)-1.png", "name": "", "plans": [["6 أشهر", zero, "7,150 جنيه"]]}]
    table = V.shown_plans({"cash": "42,900", "groups": groups}, [39900, 42900])
    assert [(n, m) for n, m, _ in table] == [("بنك مصر", 6), ("بنك مصر", 18), ("الإمارات دبي الوطني", 12), ("كونتكت", 9)]
    # the page opened on another version: no verdict (it once wiped every Vodafone plan)
    assert V.shown_plans({"cash": "49,900", "groups": groups}, [49900]) is None and V.shown_plans({"cash": "42,900", "groups": groups}, [39900]) is None
    assert V.shown_plans(None, [1]) is None and V.shown_plans({"cash": "", "groups": []}, [1]) is None
    cib = "الشراء CIB سعر الكاش 6 شهور 10% فائدة 0% رسوم 5,500 ج م /شهر 12 شهر 0% فائدة 0% رسوم 3,125 ج م /شهر"
    nbe = "الشراء NBE سعر الكاش 6 شهور 0% فائدة 0% رسوم 5,000 ج م /شهر سعر الكاش 9 شهور 0% فائدة 13% رسوم 3,767 ج م /شهر"
    read = {"seller": "Rayashop", "banks": [["CIB", cib], ["NBE", nbe], ["HSBC", nbe]]}
    assert R.shown_plans(read, [29999]) == [("البنك الأهلي", 6, R.LEAST)]      # CIB's 12 are on a dearer price; HSBC's tab never opened
    assert R.shown_plans({**read, "seller": "Other"}, [29999]) is None and R.shown_plans({"seller": "Rayashop", "banks": []}, [1]) is None
    one = lambda i, name, on, down, triple: (f"{{ id: '{i}',\n index: 1,\n name: '{name}',\n enabled: {on},\n type: 'installment',\n months: 24,\n"
                                             f" downPayment: {down},\n multiplier: 1,\n {triple} title: {{ ar: 'x' }} }},")
    page = one("qnb", "QNB", "false", 0, "tripleZero: true,") + one("qnb-private", "QNB Private", "true", 0, "tripleZero: true,") \
        + one("cib", "CIB", "true", 25, "") + one("misr", "Banque Misr", "true", 0, "")
    assert I.tradeline_plans(page) == [("QNB Private", 24)] and I.tradeline_plans("<html>") is None
    # what was read is shared, replaces the hand-read tables, and stops counting after 3 days
    db = DB(":memory:")
    assert db.plan_table("vodafone") is None
    db.set_plan_table("vodafone", table)
    v = V.Vodafone(None, "x")
    v.plans_read = db.plan_table("vodafone")
    at = v.plans_read[0]
    p = _prod("vodafone", "1", "Samsung Galaxy S26 FE 512GB", 42900, category="mobiles")
    v.apply_plans([p], now=at + 86400)
    assert dict(I.decode(p.installment)[3]) == {"بنك مصر": 18, "الإمارات دبي الوطني": 12, "كونتكت": 9}
    assert R.checked_plan(29999, read=(at, []), now=at + 60) is None         # read again, and the plan is gone
    assert R.checked_plan(29999, read=(at, [("CIB", 12, 7000.0)]), now=at + 60)[:2] == ("CIB", 12)
    assert R.checked_plan(29999, read=(at, [("CIB", 12, 7000.0)]), now=R.CHECKED_AT + 90 * 86400) is None
    t = _prod("tradeline", "9", "iPhone 16e 128GB", 49500, category="mobiles")
    db.record(t)
    db.set_store_installment("tradeline", None)
    assert db.installment(db.con.execute("SELECT * FROM products").fetchone()) is None
    db.set_store_installment("tradeline", I.best([("QNB Private", 24)]))
    assert db.installment(db.con.execute("SELECT * FROM products").fetchone())[:2] == ("QNB Private", 24)


def test_shown_plans_step():
    """The scanner's step: a table on both Vodafone pages is kept, a page without one changes nothing."""
    import asyncio
    from types import SimpleNamespace as NS
    from pricebot import pageview
    from pricebot.scanner import Scanner
    db = DB(":memory:")
    for i, price in enumerate((9000, 42900)):
        p = _prod("vodafone", str(i), f"Samsung Galaxy S2{i} 256GB", price, category="mobiles")
        p.installment, p.url = "بنك مصر|6", f"https://eshop.vodafone.com.eg/ar/prod/p{price}"
        db.record(p)

    async def fetch(url):
        return [NS(price=float(url.rsplit("p", 1)[1]), in_stock=True), NS(price=1.0, in_stock=True)]
    zero = "0.0% فائدة -0.0% مصاريف إدارية"
    seen = []

    async def read_page(url, ua, steps):
        seen.append(url)
        price = float(url.rsplit("p", 1)[1])
        plans = [["6 أشهر", zero, f"{price / 6:.2f} جنيه"]] + ([["12 أشهر", zero, f"{price / 12:.2f} جنيه"]] if price > 9000 else [])
        return [{"cash": f"{price:,.0f}", "groups": [{"logo": "x/Cib_Logo.png", "name": "", "plans": plans}]}]
    store = NS(blocked=False, fetch_versions=fetch, user_agent="PriceBotEG", plans_read=None)
    s = NS(db=db, stores={"vodafone": store}, SHOWN_PLANS=Scanner.SHOWN_PLANS)
    was = pageview.read_page, pageview.browser_path
    try:
        pageview.read_page, pageview.browser_path = read_page, lambda: "edge"
        asyncio.run(Scanner.refresh_shown_plans(s))
        assert store.plans_read[1] == [("CIB", 6, 500.0)] and len(seen) == 2     # 12 months only on the dear one: left out
        asyncio.run(Scanner.refresh_shown_plans(s))
        assert len(seen) == 2                                                    # not again within 6 hours

        async def nothing(url, ua, steps):
            return [None]
        pageview.read_page = nothing
        db.con.execute("UPDATE meta SET value='0' WHERE key LIKE '%:plans:vodafone' AND key NOT LIKE 'inst:%'")
        asyncio.run(Scanner.refresh_shown_plans(s))
        assert store.plans_read[1] == [("CIB", 6, 500.0)]
    finally:
        pageview.read_page, pageview.browser_path = was


def test_tradeline_plan_is_for_private_cards():
    from pricebot import installments as I
    plan = I.checked("tradeline", I.CHECKED_AT + 86400)
    assert plan == ("QNB Private", 24, (24,), ()) and I.not_the_card(plan, "QNB") and I.not_the_card(plan, "CIB")
    assert I.checked("tradeline", I.CHECKED_AT + 8 * 86400) is None and I.checked("kimo", I.CHECKED_AT + 60) is None


def test_jumia_terms():
    from pricebot import installments as I
    valu = ("<h1>قسط مشترياتك بدون فوائد وبدون مقدم وبدون مصاريف مع ValU</h1><b>3</b><span>شهور</span> <p>فترة التقسيط</p>"
            "<li>التقسيط متاح من 3 شهور حتى 60 شهرًا بفائدة</li>")
    halan = "<h1>قسط مشترياتك مع حالا بدون فوائد وبدون مقدم وبدون مصاريف إدارية حتى 3 شهور</h1>"
    misr = "<h1>عروض التقسيط من بنك مصر</h1> 6 / 9 / 12 شهرًا 0% فوائد تُطبق المصاريف الإدارية بنسبة 9% أو 12% أو 15%"
    assert I.jumia_plan(valu, "فاليو") == [("فاليو", 3)] and I.jumia_plan(halan, "حالًا") == [("حالًا", 3)]
    assert I.jumia_plan(misr, "بنك مصر") == [] and I.jumia_plan("", "x") == []

    class Shop:
        blocked = False

        async def _get(self, url, extra_headers=None):
            return valu if "valu" in url else halan
    db = DB(":memory:")
    db.record(_prod("jumia", "1", "Samsung Galaxy A57 256GB", 30000, category="mobiles"))
    asyncio.run(Scanner(Config(), db, {"jumia": Shop()}, None).refresh_jumia_plans())
    plan = db.installment(db.con.execute("SELECT * FROM products").fetchone())
    assert plan[1] == 3 and dict(plan[3]) == {"فاليو": 3, "حالًا": 3} and I.bank_months(plan, "CIB") is None


def test_each_phone_has_its_own_plans():
    """2B gives CIB 18 months on one phone and nothing on the next: what three phones had in common was told of all."""
    import json
    from pricebot import installments as I
    from pricebot.stores.twob import TwoB
    from pricebot.stores.vodafone import Vodafone
    plan = lambda name, *months: {"name": name, "plans": [{"months": m, "deposit": "0%", "fees": "0%", "interest": "0% فوائد",
                                                          "monthly": str(round(54000 / m))} for m in months]}
    page = lambda *banks: ('<h1 class="page-title">x</h1><div class="product-info-main"><span data-price-type="finalPrice" '
                           'data-price-amount="54000"></span></div><script type="application/json" data-bnpl-data>'
                           + json.dumps({"fintech": [plan("valu", 1, 12)], "banks": list(banks)}) + "</script>")
    db, cfg = DB(":memory:"), Config()
    for sku, title in (("1", "Xiaomi 17T Pro 512GB"), ("2", "Samsung Galaxy A57 256GB"), ("3", "Oppo Reno 15 256GB")):
        db.record(_prod("twob", sku, title, 54000, category="mobiles"))
    store, asked = TwoB(None, "x"), []

    async def get(url, extra_headers=None):
        asked.append(url)
        return page(plan("CIB", 6, 12, 18)) if len(asked) == 1 else page() if len(asked) == 2 else "<html>busy</html>"
    store._get = get
    sc = Scanner(cfg, db, {"twob": store}, None)
    first = [r["key"] for r in db.pages_to_read("twob")]
    asyncio.run(sc.refresh_twob_plans())
    rows = {r["key"]: r for r in db.con.execute("SELECT * FROM products")}
    assert I.bank_months(db.installment(rows[first[0]]), "CIB") == 18
    assert db.installment(rows[first[1]])[0] == "فاليو" and I.options_of(db.installment(rows[first[1]])) == (12,)
    assert db.installment(rows[first[2]]) is None                       # a page without the table says nothing
    assert [r["key"] for r in db.pages_to_read("twob")] == [first[2]]   # the two read today wait for tomorrow
    db.set_store_installment("twob", ("فرصة", 6))
    db.set_page_installment(rows[first[1]], None)
    assert db.installment(rows[first[1]]) is None                       # its own page beats the shop's plan
    js = """var rawData = { banks: [plan('CIB', LOGO.cib, 12, 0), plan('Banque Misr', LOGO.misr, 24, 20)],
      bnpl: [{ name: 'Forsa', l: LOGO.forsa, m: 9, admin: 0, down: 0 }, { name: 'Seven', l: LOGO.seven, m: 12, admin: 0, storeOnly: true },
      { name: 'Souhoola', l: LOGO.s, m: 9, admin: 0, down: 0, exp: 1797372000000 }, { name: 'Halan', l: LOGO.h, range: '6–30' }] };"""
    assert I.xprs_plans(js, 1798000000) == [("CIB", 12), ("فرصة", 9)] and I.xprs_plans("<html>", 0) == []
    vf = ('<script type="application/ld+json">{"@type":"Product","name":"Redmi Note 17 256GB","sku":"9","offers":{"price": 15999,'
          '"availability":"InStock"}}</script><p><!----> %s <!----><!----> جنيه <!--ngtns--> شهريًا لمدة 12 شهرًا </p>')
    read = lambda monthly: Vodafone(None, "x").parse_products(vf % monthly, "u")[0].installment
    assert read("1,333") == "فودافون|12" and read("1,533") is None      # the second one has interest


def test_what_a_title_begins_with_is_what_it_is():
    ask, _ = _shop(("زجاجة مياه دائرية بتصميم شكل كرة قدم", 90), ("كرة قدم مقاس 5 جلد", 300), ("كرة قدم للتدريب", 250), ("كرة قدم بلاستيك", 120),
                   ("فرشاة سيليكون لتنظيف زجاجة المياه", 34), ("زجاجة مياه 650 مل", 42), ("زجاجة مياه حرارية", 200), ("زجاجة مياه رياضية", 99))
    assert ask("كرة قدم") == [3, 2, 1]
    assert ask("زجاجة مياه") == [5, 0, 7, 6]


def test_a_makers_own_and_not_what_only_fits_it():
    ask, _ = _shop(("سماعة بلوتوث متوافقة مع سامسونج وايفون", 120), ("سماعة سامسونج سلكية 3.5 مم", 549), ("سماعة سامسونج تايب سي", 899))
    assert ask("سماعة سامسونج") == [1, 2]


def test_what_people_say_finds_what_stores_write():
    ask, _ = _shop(("زجاجة مياه حرارية استانلس", 200), ("وسادة نوم طبية", 180), ("كرة قدم مقاس 5 جلد", 300), ("مقلاة جرانيت 24 سم", 350),
                   ("طاولة قهوة خشب", 900), ("شاحن سيارة سريع 48 وات", 234), ("شراب سعال للاطفال", 60), ("جوارب رياضية قطن", 90), ("مثبتات لتثبيت الوسادة", 20))
    for said, i in (("ازازة مية", 0), ("مخدة", 1), ("كورة قدم", 2), ("طاسة", 3), ("ترابيزة", 4), ("شاحن عربية", 5)):
        assert i in ask(said), said
    assert ask("جوارب") == [7]                                    # not the cough syrup, though "شراب" is said for both


def test_a_version_vodafone_sold_out_of_is_taken_off():
    """Its page says OutOfStock for each version: the old price goes at once, not after two days."""
    import asyncio, json
    from pricebot.stores.vodafone import Vodafone
    v = lambda sku, name, price, state: {"sku": sku, "name": name, "offers": {"price": price, "availability": "https://schema.org/" + state}}
    page = lambda *vs: '<script type="application/ld+json">%s</script>' % json.dumps(
        {"@type": "ProductGroup", "name": "x", "offers": {"price": 1, "availability": "https://schema.org/OutOfStock"}, "hasVariant": list(vs)})
    store = Vodafone(None, "x")

    async def get(url):
        return store.page
    store._get = get
    store.page = page(v("1", "iPhone 18 Pro Max 256GB Black", 115799, "OutOfStock"), v("2", "iPhone 18 Pro Max 1TB Glacier", 180199, "InStock"))
    got = {p.sku: p.in_stock for p in asyncio.run(store.crawl("/ar/prod/iphone-18-pro-max", 1))}
    assert got == {"1": False, "2": True}
    from pricebot.scanner import Scanner
    row = {"url": "u", "key": "vodafone:1", "brand": "apple", "model_key": None, "category": "mobiles", "title": "iPhone 18 Pro Max 256GB Black"}
    same = asyncio.run(Scanner.fetch_same(store, row))                    # an old price looked at again: sold out
    assert same.sku == "1" and not same.in_stock
    assert asyncio.run(store.fetch("u")).sku == "2"                       # the cheaper one can't be bought
    store.page = page(v("1", "Samsung Galaxy A17 256GB Black", 14999, "OutOfStock"))
    p = asyncio.run(store.fetch("u"))
    assert p.sku == "1" and not p.in_stock
