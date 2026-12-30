"""SQLite storage: products, price history, users, watches, keywords, sent alerts."""
from __future__ import annotations

import json
import os
import re
import logging
import sqlite3
import threading
import html
import time
from typing import NamedTuple

from .stores import Product
from .words import count

ALL_STORES = "amazon,jumia,noon,btech,dream2000,vodafone,alsheikh,mobilaty,twob,orange,raya,tradeline,kimo,xprs"
KEYS_VERSION = "21"
KEEP_DAYS = 120    # price history kept
GONE_DAYS = 21     # a non-phone product not seen this long is gone from the store (full rotation takes ~3 days)   # bump when brand / section / model-key rules change: stored products get recomputed

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, text TEXT NOT NULL, kb TEXT, photo TEXT,
    created INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS outbox_chat ON outbox(chat_id, id);
CREATE TABLE IF NOT EXISTS products (
    key TEXT PRIMARY KEY, store TEXT, sku TEXT, title TEXT, url TEXT, image TEXT,
    last_price REAL, last_list_price REAL, first_seen INTEGER, last_seen INTEGER
);
CREATE TABLE IF NOT EXISTS prices (
    key TEXT, price REAL, ts INTEGER
);
CREATE INDEX IF NOT EXISTS idx_prices_key_ts ON prices(key, ts);
CREATE TABLE IF NOT EXISTS users (
    chat_id INTEGER PRIMARY KEY,
    stores TEXT DEFAULT '{ALL_STORES}',
    min_drop INTEGER DEFAULT 20,
    paused INTEGER DEFAULT 0,
    joined INTEGER
);
CREATE TABLE IF NOT EXISTS watches (
    chat_id INTEGER, key TEXT, target REAL, created INTEGER,
    UNIQUE(chat_id, key)
);
CREATE TABLE IF NOT EXISTS keywords (
    chat_id INTEGER, keyword TEXT, created INTEGER,
    UNIQUE(chat_id, keyword)
);
CREATE TABLE IF NOT EXISTS alerts (
    chat_id INTEGER, key TEXT, price REAL, ts INTEGER
);
CREATE INDEX IF NOT EXISTS idx_alerts ON alerts(chat_id, key, ts);
CREATE TABLE IF NOT EXISTS tombstones (
    kind TEXT, chat_id INTEGER, ref TEXT, ts INTEGER,
    UNIQUE(kind, chat_id, ref, ts)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS codes (
    store TEXT, code TEXT, details TEXT, first_seen INTEGER, last_seen INTEGER,
    PRIMARY KEY(store, code)
);
"""

# store a new history point only if the price moved or the last point is this old
DAY_S = 86400
HISTORY_HEARTBEAT = 6 * 3600          # phones
HISTORY_HEARTBEAT_OTHER = 24 * 3600   # everything else: keeps the shared database small


_NET = re.compile(r"(?:5g|4g)$")


def _model_part(key: str | None) -> str | None:
    parts = (key or "").split("|")
    return _NET.sub("", parts[1]) if len(parts) > 1 and parts[1] else None


_NAMED_ONLY = {"iphoneair", "iphoneduo", "iphonese", "noteedge", "sparkslim"}      # phones without a number


class Named(NamedTuple):
    """The phone a search names. Several when the words fit several ("C71": the Realme and the Poco)."""
    phones: tuple[tuple[str, str], ...]          # (maker, model): ("samsung", "s26fe")
    size: int                                    # GB; 0: any
    net: str                                     # "5g", "4g" or "": any

    def is_it(self, key: str | None) -> bool:
        return bool(key) and (key.split("|")[0], _model_part(key)) in self.phones


def _of_net(rows: list, net: str) -> list:
    """"A17 5G" isn't the A17 4G. The key says so where a phone comes in both; else a title that says the other one."""
    if not net:
        return rows
    is5 = [r for r in rows if (r["model_key"] or "").split("|")[1].endswith("5g")]
    if net == "5g":                                  # an S26 has one version, so few titles say "5G"; a C100 without it is a 4G
        from .verify import one_version
        rows = [r for r in rows if one_version(*r["model_key"].split("|")[:2])]
        return is5 or [r for r in rows if not re.search(r"(?<![a-z0-9])(?:4g|lte)(?![a-z0-9])|الجيل الرابع", (r["title"] or "").lower())]
    five = {r["key"] for r in is5}
    return [r for r in rows if r["key"] not in five and not re.search(r"(?<![a-z0-9])5g(?![a-z0-9])|الجيل الخامس", (r["title"] or "").lower())]


def same_model_only(rows, query: str):
    """"S26" means the S26: not the S26 FE, S26+ or S26 Ultra, whose titles also hold "S26".
    A row is dropped when its model is the asked model plus more (fe, plus, ultra, pro, max, e...);
    "Note 17 Pro" still finds "Redmi Note 17 Pro 5G". Rows without a known model, and other brands, stay."""
    from .verify import model_key
    asked: dict[str, str | None] = {}
    out = []
    for r in rows:
        brand = (r["model_key"] or "").split("|")[0] if r["model_key"] else None
        mine = _model_part(r["model_key"])
        if not brand or not mine or r["category"] != "mobiles":
            out.append(r)
            continue
        if brand not in asked:
            w = _model_part(model_key(brand, query))
            asked[brand] = w if w and re.search(r"[a-z]", w) and re.search(r"\d", w) else None
        want = asked[brand]
        if not want or mine == want or (mine.endswith(want) and not want[0].isdigit()):
            out.append(r)
    return out


log = logging.getLogger(__name__)
SLOW_HOLD = 2.0          # seconds: a query that keeps the others waiting this long gets logged


class _Rows:
    """A query's whole answer, read while the lock was held: rows, rowcount and lastrowid, like a cursor."""
    __slots__ = ("_rows", "_at", "rowcount", "lastrowid", "description")

    def __init__(self, rows, rowcount, lastrowid, description):
        self._rows, self._at = rows or [], 0
        self.rowcount, self.lastrowid, self.description = rowcount, lastrowid, description

    def fetchone(self):
        if self._at >= len(self._rows):
            return None
        self._at += 1
        return self._rows[self._at - 1]

    def fetchall(self):
        rest, self._at = self._rows[self._at:], len(self._rows)
        return rest

    def fetchmany(self, size=1):
        part = self._rows[self._at:self._at + size]
        self._at += len(part)
        return part

    def __iter__(self):
        while (r := self.fetchone()) is not None:
            yield r


def _slices(rows: list, n: int):
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


class PlainRow(dict):
    """A database row that can travel to another process."""
    def __getitem__(self, k):
        return list(self.values())[k] if isinstance(k, int) else super().__getitem__(k)


class LockedConnection:
    """One sqlite connection shared by the event loop and the worker threads (/top, the web export, the sync).
    sqlite3 keeps one cache of prepared statements per connection, so two threads running the same query at the same
    moment step on each other's statement ("bad parameter or other API misuse"). Every query, with reading its rows,
    now runs alone; anything else (backup, row_factory, total_changes...) goes straight to the connection."""

    def __init__(self, con: sqlite3.Connection):
        object.__setattr__(self, "_con", con)
        object.__setattr__(self, "_lock", threading.RLock())

    def _run(self, fn, *args):
        with self._lock:
            t = time.monotonic()
            cur = fn(*args)
            rows = cur.fetchall() if cur.description else None
            took = time.monotonic() - t
        if took > SLOW_HOLD:
            log.warning("database: one query held the others for %.1f s: %s", took, str(args[0])[:80])
        return _Rows(rows, cur.rowcount, cur.lastrowid, cur.description)

    def execute(self, sql, params=()):
        return self._run(self._con.execute, sql, params)

    def executemany(self, sql, seq):
        return self._run(self._con.executemany, sql, seq)

    def executescript(self, script):
        return self._run(self._con.executescript, script)

    def commit(self):
        with self._lock:
            self._con.commit()

    def rollback(self):
        with self._lock:
            self._con.rollback()

    def __getattr__(self, name):
        return getattr(self._con, name)

    def __setattr__(self, name, value):
        setattr(self._con, name, value)

    def __enter__(self):
        self._lock.acquire()
        return self._con.__enter__()

    def __exit__(self, *exc):
        try:
            return self._con.__exit__(*exc)
        finally:
            self._lock.release()


_AR3 = re.compile(r"[\u0621-\u064a]")


class DB:
    def reader(self):
        """A connection of its own for one long read in a worker thread (the whole catalogue for the web export), so it
        never keeps the bot waiting on the shared one. It sees what was committed; an in-memory database has only
        the shared connection."""
        if not self.path or self.path == ":memory:" or self.path.startswith("file::memory:"):
            return self.con
        con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
        con.row_factory = sqlite3.Row
        return con

    def __init__(self, path: str, wal: bool | None = None, scratch: bool = False):
        """wal: the bot answers from this file while its crawl process (worker.py) writes to it. In WAL mode neither
        waits for the other, and saving a price needs no disk flush (5 ms each, times ten thousand prices a crawl, was
        the bot's longest silence). Off for copies that are only opened to be merged or sent.
        scratch: a file that is made, sent and deleted: no need to survive a power cut."""
        if wal is None:
            wal = os.getenv("DB_WAL", "") == "1"
        self.path = path
        # two processes write to a WAL database, a few milliseconds each time: wait for one's turn, don't give up
        self.con = LockedConnection(sqlite3.connect(path, check_same_thread=False, timeout=60 if wal else 5))
        self.con.row_factory = sqlite3.Row
        if wal and path and not path.startswith((":memory:", "file::memory:")):
            self.con.execute("PRAGMA journal_mode=WAL")
            self.con.execute("PRAGMA synchronous=NORMAL")
        elif scratch:
            self.con.execute("PRAGMA journal_mode=MEMORY")
            self.con.execute("PRAGMA synchronous=OFF")
        self.con.executescript(SCHEMA)
        cols = {r["name"] for r in self.con.execute("PRAGMA table_info(products)")}
        for col, typ in (("brand", "TEXT"), ("category", "TEXT"), ("coupon", "TEXT"), ("coupon_price", "REAL"),
                         ("model_key", "TEXT"), ("tax", "TEXT"), ("peers", "TEXT"), ("norm", "TEXT"), ("inst", "TEXT"),
                         ("oos_at", "INTEGER")):   # oos_at: when the store last said "out of stock"
            if col not in cols:   # upgrade older databases
                self.con.execute(f"ALTER TABLE products ADD COLUMN {col} {typ}")
        self.con.execute("CREATE INDEX IF NOT EXISTS idx_products_model ON products(model_key)")
        self.con.execute("CREATE INDEX IF NOT EXISTS idx_products_seen ON products(last_seen)")
        # search reads only this (date, name) index, not the wide rows with their peer lists
        self.con.execute("CREATE INDEX IF NOT EXISTS idx_products_seen_norm ON products(last_seen, norm)")
        # and a search that names a phone only this one: 6,000 names instead of 100,000
        self.con.execute("CREATE INDEX IF NOT EXISTS idx_phones_seen ON products(last_seen, norm) WHERE category='mobiles'")
        self.con.execute("CREATE INDEX IF NOT EXISTS idx_products_url ON products(url)")      # pasted links
        from .catalog import normalize_text
        for r in self.con.execute("SELECT key, title FROM products WHERE norm IS NULL").fetchall():
            self.con.execute("UPDATE products SET norm=? WHERE key=?", (normalize_text(r["title"]), r["key"]))
        if "prio" not in {r["name"] for r in self.con.execute("PRAGMA table_info(outbox)")}:
            self.con.execute("ALTER TABLE outbox ADD COLUMN prio REAL DEFAULT 0")
        if "silent" not in {r["name"] for r in self.con.execute("PRAGMA table_info(outbox)")}:
            self.con.execute("ALTER TABLE outbox ADD COLUMN silent INTEGER DEFAULT 0")   # delivered without a sound
        kcols = {r["name"] for r in self.con.execute("PRAGMA table_info(keywords)")}
        if "target" not in kcols:
            self.con.execute("ALTER TABLE keywords ADD COLUMN target REAL")
            self.con.execute("ALTER TABLE keywords ADD COLUMN best REAL")   # cheapest price already reported
        ucols = {r["name"] for r in self.con.execute("PRAGMA table_info(users)")}
        if "scope" not in ucols:
            self.con.execute("ALTER TABLE users ADD COLUMN scope TEXT DEFAULT 'all'")   # 'all' or 'mobiles'
        if "night" not in ucols:      # 1: alerts between midnight and 8 AM wait for the morning
            self.con.execute("ALTER TABLE users ADD COLUMN night INTEGER DEFAULT 1")
        # what people search for, for /trending: the words, the day and a salted hash of the chat, never the chat id
        self.con.execute("CREATE TABLE IF NOT EXISTS searches (q TEXT, day TEXT, who TEXT, UNIQUE(q, day, who))")
        self.con.execute("CREATE TABLE IF NOT EXISTS inst_events (key TEXT, before INTEGER, after INTEGER, ts INTEGER)")
        # a whole phone (model + storage) watched across every store: told when its lowest price breaks `best`
        self.con.execute("CREATE TABLE IF NOT EXISTS model_watches (chat_id INTEGER, model TEXT, title TEXT, "
                         "best REAL, created INTEGER, UNIQUE(chat_id, model))")
        self.con.execute("CREATE TABLE IF NOT EXISTS held (chat_id INTEGER, key TEXT, price REAL, reason TEXT, ts INTEGER)")
        if "bank" not in ucols:       # the user's bank card, for installment lengths
            self.con.execute("ALTER TABLE users ADD COLUMN bank TEXT")
        if "changed" not in ucols:
            self.con.execute("ALTER TABLE users ADD COLUMN changed INTEGER DEFAULT 0")  # settings changed at
        # stores added later are switched on for everyone who had the original three
        self.con.execute("UPDATE users SET stores=? WHERE stores IN ('amazon,jumia,noon', "
                         "'amazon,jumia,noon,btech,dream2000', 'amazon,jumia,noon,btech,dream2000,vodafone', "
                         "'amazon,jumia,noon,btech,dream2000,vodafone,alsheikh', 'amazon,jumia,noon,btech,dream2000,vodafone,alsheikh,mobilaty', "
                         "'amazon,jumia,noon,btech,dream2000,vodafone,alsheikh,mobilaty,twob', "
                         "'amazon,jumia,noon,btech,dream2000,vodafone,alsheikh,mobilaty,twob,orange', "
                         "'amazon,jumia,noon,btech,dream2000,vodafone,alsheikh,mobilaty,twob,orange,raya', "
                         "'amazon,jumia,noon,btech,dream2000,vodafone,alsheikh,mobilaty,twob,orange,raya,tradeline', "
                         "'amazon,jumia,noon,btech,dream2000,vodafone,alsheikh,mobilaty,twob,orange,raya,tradeline,kimo')",
                         (ALL_STORES,))
        if self.meta_get("direct_links") != "1":           # old Pricena links -> the store's own page
            from .links import direct_url
            rows = self.con.execute("SELECT key, store, url, title FROM products "
                                    "WHERE store IN ('amazon','noon') AND url LIKE '%pricena.com%'").fetchall()
            self.con.executemany("UPDATE products SET url=? WHERE key=?",
                                 [(direct_url(r[1], r[2], r[3]), r[0]) for r in rows])
            self.meta_set("direct_links", "1")
        if self.meta_get("direct_p7") != "1":              # offers read from phones7: the store itself, not phones7
            from .links import direct_url
            rows = self.con.execute("SELECT key, store, url, title FROM products "
                                    "WHERE store IN ('noon','amazon') AND url LIKE '%phones7.com%'").fetchall()
            self.con.executemany("UPDATE products SET url=? WHERE key=?",
                                 [(direct_url(r[1], r[2], r[3]), r[0]) for r in rows])
            self.meta_set("direct_p7", "1")
        if self.meta_get("mobilaty_keys") != "1":
            # Mobilaty products were once saved under the digits of their name ('Band 11' -> mobilaty:11), so
            # different products shared a key and their prices mixed into fake 80% drops. They come back under
            # their own key; the mixed ones stop counting as current prices, and their history goes.
            bad = [r[0] for r in self.con.execute(
                "SELECT key FROM products WHERE store='mobilaty' AND length(sku) < 5 AND sku NOT GLOB '*[^0-9]*'")]
            for k in bad:
                self.con.execute("DELETE FROM prices WHERE key=?", (k,))
                self.con.execute("UPDATE products SET last_seen=MIN(last_seen, ?) WHERE key=?",
                                 (int(time.time()) - 30 * 86400, k))
            self.meta_set("mobilaty_keys", "1")
        if self.meta_get("phones_refiled") != "1":
            self._refile_phones()
            self.meta_set("phones_refiled", "1")
        if (was := self.meta_get("keys_version")) != KEYS_VERSION:
            # 21 reads phones' names better and nothing else: 4,000 rows, not a wait of minutes over 190,000
            self._rekey("WHERE category='mobiles'" if was == "20" else "")
            self.meta_set("keys_version", KEYS_VERSION)
            self.meta_set("used_keys", "1")
        elif self.meta_get("used_keys") != "1":     # renewed and used ones got a key of their own
            self._rekey("WHERE " + " OR ".join(f"title LIKE '%{w}%'" for w in ("renewed", "refurb", "used", "like new",
                                                                               "owned", "مستعمل", "جدد")))
            self.meta_set("used_keys", "1")
        self.con.commit()

    def _rekey(self, which: str = "") -> None:
        """Recompute brand, section and model key of stored products after the matching rules improved."""
        from .catalog import (is_accessory_title, is_tablet_title, looks_like_brand_phone, normalize_brand,
                              normalize_text, section_for)
        from .verify import product_key
        rows = self.con.execute(f"SELECT key, title, brand, category, last_price FROM products {which}").fetchall()
        for r in rows:
            title = html.unescape(r["title"] or "")
            if title != r["title"]:               # saved before titles were unescaped ('&quot;')
                self.con.execute("UPDATE products SET title=?, norm=? WHERE key=?",
                                 (title, normalize_text(title), r["key"]))
                r = {**dict(r), "title": title}
            brand = normalize_brand(r["brand"], r["title"])
            cat = r["category"]
            if cat == "mobiles" and is_tablet_title(r["title"]):
                cat = "تابلت"
            elif cat == "mobiles" and is_accessory_title(r["title"]):
                cat = section_for(r["title"], None) or "أخرى"
            elif cat != "mobiles" and not is_tablet_title(r["title"]) and looks_like_brand_phone(brand, r["title"],
                                                                                              r["last_price"] or 0):
                cat = "mobiles"
            elif cat != "mobiles":
                # the title's own words decide; else the section it already has (it came from the store's category
                # page, which isn't stored: passing our label as the store's category lost 5,000 sections per rekey)
                cat = section_for(r["title"], None) or cat or "أخرى"
            self.con.execute("UPDATE products SET brand=?, category=?, model_key=? WHERE key=?",
                             (brand, cat, product_key(brand, r["title"], cat), r["key"]))

    # ---------- products & prices ----------
    def record(self, p: Product, now: int | None = None) -> None:
        from .catalog import looks_like_brand_phone, normalize_brand, normalize_text, section_for
        from .verify import product_key, tax_status
        now = now or int(time.time())
        p.title = html.unescape(p.title or "").strip()   # some stores send '&quot;' in titles
        from .links import direct_url, own_coupon
        p.url = direct_url(p.store, p.url, p.title)       # the store's own page, not Pricena's
        p.coupon = own_coupon(p.store, p.coupon)
        p.brand = normalize_brand(p.brand, p.title)
        from .catalog import is_accessory_title, is_tablet_title, too_cheap_for_a_phone
        if p.category == "mobiles" and (is_accessory_title(p.title) or too_cheap_for_a_phone(p.brand, p.price)):
            p.category = None                     # filed with phones, but it's a microphone / charger / case
        if p.category == "mobiles" and is_tablet_title(p.title):
            p.category = "تابلت"                 # "Galaxy Tab S10 FE" is not the phone "S10 FE"
        elif p.category != "mobiles" and not is_tablet_title(p.title) and looks_like_brand_phone(p.brand, p.title, p.price):
            p.category = "mobiles"
        if p.category != "mobiles":
            p.category = section_for(p.title, p.category) or "أخرى"
        if p.list_price and p.price >= 300 and p.list_price > 4 * p.price:
            p.list_price = None                   # "كان 100,000": a seller's made-up number, not a discount
        if p.coupon_price and p.coupon_price < 0.4 * p.price:
            p.coupon_price = None                 # a coupon read wrong ("100% شعر أقوى" in the name)
        mkey = product_key(p.brand, p.title, p.category)
        tax = tax_status(f"{p.title} {p.seller or ''}")
        new_inst = getattr(p, "installment", None)
        if new_inst:                         # the 0% plan got longer: remembered for the daily digest
            from .installments import decode
            old = self.con.execute("SELECT inst FROM products WHERE key=?", (p.key,)).fetchone()
            before = (decode(old[0]) or (None, 0))[1] if old and old[0] else 0
            after = (decode(new_inst) or (None, 0))[1]
            if old is not None and after > before:
                self.con.execute("INSERT INTO inst_events(key, before, after, ts) VALUES(?,?,?,?)",
                                 (p.key, before, after, now))
        self.con.execute(
            """INSERT INTO products(key, store, sku, title, url, image, last_price, last_list_price,
                                   first_seen, last_seen, brand, category, coupon, coupon_price, model_key, tax, peers,
                                   norm, inst)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(key) DO UPDATE SET title=excluded.title, url=excluded.url,
                 image=COALESCE(excluded.image, products.image), last_price=excluded.last_price,
                 last_list_price=excluded.last_list_price, last_seen=excluded.last_seen,
                 brand=COALESCE(excluded.brand, products.brand),
                 category=COALESCE(excluded.category, products.category), coupon=excluded.coupon,
                 coupon_price=excluded.coupon_price, model_key=excluded.model_key,
                 tax=COALESCE(excluded.tax, products.tax), peers=excluded.peers, norm=excluded.norm, oos_at=NULL,
                 inst=excluded.inst""",
            (p.key, p.store, p.sku, p.title, p.url, p.image, p.price, p.list_price, now, now,
             (p.brand or "").lower() or None, p.category, p.coupon, p.coupon_price, mkey, tax,
             json.dumps(p.peers, ensure_ascii=False) if p.peers else None, normalize_text(p.title),
             getattr(p, "installment", None)),
        )
        last = self.con.execute(
            "SELECT price, ts FROM prices WHERE key=? ORDER BY ts DESC LIMIT 1", (p.key,)
        ).fetchone()
        beat = HISTORY_HEARTBEAT if p.category == "mobiles" else HISTORY_HEARTBEAT_OTHER
        if last is None or last["price"] != p.price or now - last["ts"] >= beat:
            self.con.execute("INSERT INTO prices(key, price, ts) VALUES(?,?,?)", (p.key, p.price, now))
        self.con.commit()

    def history(self, key: str, since: int) -> list[sqlite3.Row]:
        return self.con.execute(
            "SELECT price, ts FROM prices WHERE key=? AND ts>=? ORDER BY ts", (key, since)
        ).fetchall()

    def recent(self, since: int, category: str | None = None) -> list[sqlite3.Row]:
        q = "SELECT * FROM products WHERE last_seen>=?"
        args: list = [since]
        if category:
            q += " AND category=?"
            args.append(category)
        return self.con.execute(q, args).fetchall()

    def stats(self) -> dict:
        one = lambda q: self.con.execute(q).fetchone()[0]
        return {"products": one("SELECT COUNT(*) FROM products"),
                "mobiles": one("SELECT COUNT(*) FROM products WHERE category='mobiles'"),
                "stores": dict(self.con.execute("SELECT store, COUNT(*) FROM products GROUP BY store").fetchall()),
                "points": one("SELECT COUNT(*) FROM prices"),
                "users": one("SELECT COUNT(*) FROM users")}

    # ---------- outbox: alerts wait here and go out one at a time per chat ----------
    OUTBOX_CAP = 20            # waiting alerts per chat; more than that in one crawl is noise
    OUTBOX_MAX_AGE = 6 * 3600  # a price from 6 hours ago is not news

    PRIO_ASKED = 1000          # a price the user is watching: before any deal they didn't ask about
    PRIO_NOW = 5000            # goes out at the next look, without waiting for the pause between two alerts

    def outbox_add(self, chat_id, text: str, kb: str | None = None, photo: str | None = None,
                   now: int | None = None, prio: float = 0, silent: bool = False) -> bool:
        """Queue an alert. When the chat's queue is full, a stronger alert pushes out the weakest one."""
        n = self.con.execute("SELECT COUNT(*) FROM outbox WHERE chat_id=?", (str(chat_id),)).fetchone()[0]
        if n >= self.OUTBOX_CAP:
            weakest = self.con.execute("SELECT id, prio FROM outbox WHERE chat_id=? ORDER BY prio, id DESC LIMIT 1",
                                       (str(chat_id),)).fetchone()
            if weakest["prio"] >= prio:
                return False
            self.con.execute("DELETE FROM outbox WHERE id=?", (weakest["id"],))
        self.con.execute("INSERT INTO outbox(chat_id, text, kb, photo, created, prio, silent) VALUES(?,?,?,?,?,?,?)",
                         (str(chat_id), text, kb, photo, now or int(time.time()), prio, int(silent)))
        self.con.commit()
        return True

    def outbox_chats(self, now: int | None = None) -> dict[str, float]:
        """Every chat with something waiting -> how urgent its most urgent alert is."""
        now = now or int(time.time())
        if self.con.execute("SELECT 1 FROM outbox WHERE created<? LIMIT 1", (now - self.OUTBOX_MAX_AGE,)).fetchone():
            self.con.execute("DELETE FROM outbox WHERE created<?", (now - self.OUTBOX_MAX_AGE,))
            self.con.commit()             # never left open: the crawl process couldn't save a price meanwhile
        return {r[0]: r[1] or 0 for r in
                self.con.execute("SELECT chat_id, MAX(prio) FROM outbox GROUP BY chat_id ORDER BY chat_id")}

    def outbox_pop(self, chat_id) -> sqlite3.Row | None:
        """The strongest waiting alert for this chat (the oldest of equals), taken out (sent at most once)."""
        row = self.con.execute("SELECT * FROM outbox WHERE chat_id=? ORDER BY prio DESC, id LIMIT 1",
                               (str(chat_id),)).fetchone()
        if row is not None:
            self.con.execute("DELETE FROM outbox WHERE id=?", (row["id"],))
            self.con.commit()
        return row

    def outbox_clear(self, chat_id) -> None:
        self.con.execute("DELETE FROM outbox WHERE chat_id=?", (str(chat_id),))
        self.con.commit()

    def outbox_count(self, chat_id=None) -> int:
        if chat_id is None:
            return self.con.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
        return self.con.execute("SELECT COUNT(*) FROM outbox WHERE chat_id=?", (str(chat_id),)).fetchone()[0]

    def _maybe(self, terms, max_age: int, phones: bool = False) -> list[sqlite3.Row]:
        """Products seen lately that hold the query's most specific word: the few worth checking word by word."""
        # narrow down in SQL with the most specific word, then check every word in Python
        anchor = max(terms, key=lambda g: (not getattr(g, "rx", None), max(len(x) for x in g)))
        anchor = {a.split("&")[0] for a in anchor}
        anchor = [a for a in anchor if not any(b != a and b in a for b in anchor)]    # "فريزر" covers "ديب فريزر"
        likes = " OR ".join("instr(norm, ?)" for _ in anchor)
        where = "INDEXED BY idx_phones_seen WHERE category='mobiles' AND" if phones else "INDEXED BY idx_products_seen_norm WHERE"
        since = int(time.time()) - max_age
        names = None if phones else self.names()
        ids = names.holding(anchor, since) if names else [r[0] for r in self.con.execute(
            f"SELECT rowid FROM products {where} last_seen>=? AND ({likes})", [since, *anchor])]
        rows = []
        for i in range(0, len(ids), 500):              # then the whole rows, for the matches only
            chunk = ids[i:i + 500]
            rows += self.con.execute(f"SELECT * FROM products WHERE rowid IN ({','.join('?' * len(chunk))}) AND last_seen>=?",
                                     [*chunk, since]).fetchall()
        return rows

    def both(self, some, others, max_age: int) -> list:
        """Products seen lately whose name holds one of these words and one of those."""
        since, names = int(time.time()) - max_age, self.names()
        if names:
            ids = sorted(set(names.holding(list(some), since)) & set(names.holding(list(others), since)))
        else:
            either = lambda words: "(" + " OR ".join("instr(norm, ?)" for _ in words) + ")"
            ids = [r[0] for r in self.con.execute("SELECT rowid FROM products INDEXED BY idx_products_seen_norm WHERE last_seen>=? AND "
                                                  f"{either(some)} AND {either(others)}", [since, *some, *others])]
        rows = []
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            rows += self.con.execute(f"SELECT * FROM products WHERE rowid IN ({','.join('?' * len(chunk))}) AND last_seen>=?",
                                     [*chunk, since]).fetchall()
        return rows

    # ---------- the names in memory (names.py) ----------
    NAMES_FROM = 20_000              # products; a smaller shop is searched from the file as fast

    def names(self):
        """The names in memory, with what the crawl saw since. None: not read yet (a thread is on it), search the file."""
        if (self.con.execute("SELECT MAX(rowid) FROM products").fetchone()[0] or 0) < self.NAMES_FROM:
            return None
        mark = self.meta_get("merged_rows_at")         # rows that came from another copy were not "seen just now"
        names = getattr(self, "_names", None)
        if names is None or names.mark != mark or len(names) > names.first * 1.5 + 5000:
            self._read_names()
            names = getattr(self, "_names", None)
            if names is None or names.mark != mark:
                return None
        with names.lock:
            names.add_new(self.con.execute("SELECT rowid, norm, last_seen FROM products INDEXED BY idx_products_seen_norm "
                                           "WHERE last_seen>=?", (names.upto - 5,)).fetchall())
        return names

    def _read_names(self) -> None:
        if getattr(self, "_reading_names", False):
            return
        self._reading_names = True
        try:
            threading.Thread(target=self.load_names, name="names", daemon=True).start()
        except RuntimeError:                           # a host without threads: read them now
            self.load_names()

    def load_names(self) -> int:
        """Read every name into memory, on a connection of its own (half a second)."""
        from .names import Names
        names, con = Names(), None
        try:
            names.mark = self.meta_get("merged_rows_at")
            con = self.reader()
            names.first = names.add(con.execute("SELECT rowid, norm, last_seen FROM products INDEXED BY idx_products_seen_norm "
                                                "WHERE last_seen>=? ORDER BY last_seen", (int(time.time()) - 15 * 86400,)))
            if not getattr(self, "_vocab", None) or time.time() - self._vocab_at > 6 * 3600:
                self._read_words(names.texts(int(time.time()) - 7 * 86400))
            self._names = names
        except sqlite3.Error as e:                     # closing down, or a busy disk: the file answers meanwhile
            log.info("names: %s", e)
        finally:
            self._reading_names = False
            if con is not None and con is not self.con:
                con.close()
        return names.first

    def search(self, query: str, max_age: int = 3 * 86400, limit: int = 400) -> list[sqlite3.Row]:
        """Products seen lately whose title contains every word of the query (any spelling)."""
        from .catalog import PHONE_BRANDS, is_part, matches, normalize_brand, normalize_text, query_terms
        feet = re.search(r"(?<!\d)(\d{1,2})\s*(?:قدم|قدام|ft|feet)\b", normalize_text(query))
        if feet:   # "ثلاجة 18 قدم": stores mostly write litres; shops count about 24-29 litres a foot
            n = int(feet.group(1))
            rest = (normalize_text(query)[:feet.start()] + " " + normalize_text(query)[feet.end():]).strip()
            rows = self.search(rest, max_age, limit=2000) if rest else []

            def fits(title: str) -> bool:
                t = normalize_text(title)
                if re.search(rf"(?<!\d){n}\s*(?:قدم|ft|feet|cu)", t):
                    return True
                return any(n * 24 <= int(l) <= n * 29 for l in re.findall(r"(\d{3})\s*(?:لتر|l\b|liter|litre)", t))
            return [r for r in rows if fits(r["title"])][:limit]
        from .spellings import split_glued
        # "موبايل سامسونج": a phone, whether or not its title says "موبايل"
        maker, phones_only = None, False
        query = split_glued(normalize_text(query))
        rest = " ".join(self._PHONE_FILLER.sub(" ", normalize_text(query)).split())
        if rest and rest != " ".join(normalize_text(query).split()) and not self._NOT_THE_PHONE.search(rest) \
                and re.search(r"[^\W\d_]{2}", rest):
            maker = normalize_brand(None, rest)
            phones_only = maker in PHONE_BRANDS
            query = rest if phones_only else query
        if not rest and re.search(r"موبايل|تليفون|تلفون|هاتف|جوال|فون|phone|mobile", normalize_text(query)):
            return self.con.execute("SELECT * FROM products WHERE category='mobiles' AND last_seen>=? "      # just "موبايل"
                                    "ORDER BY last_price, key LIMIT ?", (int(time.time()) - max_age, limit)).fetchall()
        # "ايفون" / "galaxy" alone is the phone, not a charger for one
        if not phones_only and self._PHONE_LINE.fullmatch(rest):
            maker, phones_only = normalize_brand(None, rest), True
        terms = query_terms(query)
        if not terms:
            return []
        from . import addons
        fitting = None if phones_only else addons.search(self, query, max_age)      # "اسكرينة a57": for that very phone, and no cover
        if fitting is not None:
            return sorted(fitting, key=lambda r: (r["last_price"], r["key"]))[:limit]
        if by_model := self._phone_rows(query, max_age):       # a phone was named: that phone and no other
            sound = [r for r in by_model if not self._suspiciously_cheap(r)] or by_model
            return sorted(sound, key=lambda r: (r["last_price"], r["key"]))[:limit]
        named = self._phone_words(query)[1]
        if named and self._only_a_phone(query, named):
            # no store has that exact phone: the same one in another size ("S26 512": it comes with 256 only), else the
            # ones with its number ("nova 15" -> the Nova 15 Max), never a cover for it. The answer says so (missing_phone)
            near = self._other_sizes(query, max_age) or self._its_family(named, max_age)
            return sorted((r for r in near if not self._suspiciously_cheap(r)), key=lambda r: (r["last_price"], r["key"]))[:limit]
        from . import exact
        gadget = None if named else exact.search(self, query, max_age)       # "بودز 4": not the Buds 4 Pro, nor its case
        if gadget is not None:
            return sorted(gadget, key=lambda r: (r["last_price"], r["key"]))[:limit]
        rows = [r for r in self._maybe(terms, max_age, phones=phones_only) if matches(r["title"], terms, r["norm"])]
        if phones_only and not rows:                   # the rest of the shop is looked through when no phone fits
            rows = [r for r in self._maybe(terms, max_age) if matches(r["title"], terms, r["norm"])]
        if phones_only:
            def made_by(r) -> str | None:              # the model says it better: "أزرق جالكسي" is a Tecno's colour
                key = r["model_key"]
                return key.split("|")[0] if key else r["brand"]
            rows = [r for r in rows if r["category"] == "mobiles" and maker in (made_by(r), None)] or rows
        out = same_model_only(rows, split_glued(normalize_text(query)))
        if not phones_only and not any(getattr(g, "thing", False) for g in terms):
            from .arname import titles_called          # "زعانف" also means the "Swimming Fins" of an English title
            if found := titles_called(query):
                called, begin = found
                have = {r["key"] for r in out}
                look = re.compile(r"(?<![a-z])(?:" + "|".join(begin) + ")") if begin else None
                con, known = self.reader(), self.names()     # 100,000 names to look through: the bot doesn't wait for it
                try:
                    since = int(time.time()) - max_age
                    names = [] if not look else known.beginning(begin, since) if known and all(re.fullmatch(r"[a-z0-9 ]+", b) for b in begin) else \
                        known.matching(re.compile(look.pattern.encode()), since) if known else [
                        r for r in con.execute("SELECT rowid, norm FROM products INDEXED BY idx_products_seen_norm WHERE last_seen>=?",
                                               (since,)) if look.search(r[1])]
                    near = [r[0] for r in names if len(_AR3.findall(r[1])) < 3]
                    ids = []
                    for i in range(0, len(near), 500):
                        chunk = near[i:i + 500]
                        ids += [r[0] for r in con.execute(f"SELECT rowid, title FROM products WHERE category IS NOT 'mobiles' AND rowid IN "
                                                          f"({','.join('?' * len(chunk))})", chunk).fetchall() if called(r[1])]
                        if len(ids) >= 400:
                            break
                finally:
                    if con is not self.con:
                        con.close()
                if ids:
                    out += [r for r in self.con.execute(f"SELECT * FROM products WHERE rowid IN ({','.join('?' * len(ids))})", ids)
                            if r["key"] not in have]
                everyday = any(getattr(g, "word", False) for g in terms)     # "مخدة": the "وسادة" too (heads.only_it looks at those)
                main = [r for r in out if everyday and len(_AR3.findall(r["norm"])) >= 3 or called(r["title"])]     # the thing itself, not a title that only mentions it
                out = main if len(main) >= 3 else out
        if named and all(r["category"] == "mobiles" for r in out):
            # "s26 جديد", "s26 ضمان محلي": no title of it says that. The phone itself, not the S26 Ultra that does say it
            if itself := self._phone_rows(query, max_age, strict=False) or self._other_sizes(query, max_age, strict=False):
                return sorted(itself, key=lambda r: (r["last_price"], r["key"]))[:limit]
        from .catalog import is_accessory_title
        if not named and self._PHONE_LINE.search(normalize_text(query)) and not is_accessory_title(query):
            only = re.fullmatch(rf"(?:{self._PHONE_LINE.pattern}) \w{{0,2}}\d{{1,3}}(?: (?:pro|max|plus|ultra|fe|برو|ماكس|بلس|الترا|اف اي))*", normalize_text(query))
            out = [r for r in out if (r["category"] == "mobiles" or not only) and     # "ايفون 20": no such phone, and no cover for one
                   (r["category"] != "mobiles" or not is_accessory_title(r["title"]))]      # filed with phones by the store
        if self._PAD.search(q := normalize_text(query)):        # "دراع ps5": the pad, not a PS5 that comes with one
            pads = [r for r in out if self._PAD.search(r["norm"]) and not self._NOT_A_PAD.search(r["norm"])]
            if pads:
                return sorted(pads, key=lambda r: (r["last_price"], r["key"]))[:limit]
        if self._PHONE_COVER.search(q) and (self._PHONE_LINE.search(q) or re.search(r"(?<![a-z0-9])[asmz]\d{2}(?!\d)|سامسونج|شاومي|اوبو|ريلمي|هونر", q)):
            out = exact.for_that_phone(out, query)
        kinds = [g for g in terms if getattr(g, "thing", False)]
        if len(kinds) > 1 and (add_on := [g for g in kinds if is_part(g.asked)]):     # "ووتش كفرات": covers, either way round
            kinds = add_on[:1]
        # unless parts are what was asked for, a fridge shelf is not "the cheapest fridge"
        if not is_part(query) and not any(is_part(a) for g in kinds for a in g):      # "charger" is "شاحن"
            whole = [r for r in out if not is_part(r["title"], r["norm"])]
            out = whole or out
        # "كيبورد": keyboards, not a cleaning kit "for laptop - headphones - keyboard" (when there are keyboards)
        from .arname import asks_for_the_kind, is_kind
        from .spellings import least
        out = self._own_make(out, terms) if kinds and not is_part(query) else out
        sure = False                                   # every row was checked to be the thing itself
        if kinds:
            if not phones_only:                        # a phone with a "camera" or a gift charger is still a phone
                out = [r for r in out if r["category"] != "mobiles"] or out
            # what was asked for comes first in Arabic ("شنطة لابتوب") and last in English ("laptop bag")
            kind = kinds[-1] if kinds[-1].asked.isascii() else kinds[0]
            if "تلفزيون" in kind and len(kinds) == 1:     # "شاشة": TVs, when there are any (not a phone's spare screen)
                tvs = [r for r in out if r["category"] == "تلفزيونات"]
                out = tvs if len(tvs) >= 3 else out
            if any("شاش" in w or "تلفزيون" in w for w in kind):
                from .heads import that_size
                out = that_size(out, query)
            main = [r for r in out if is_kind(r["title"], kind, query)] if asks_for_the_kind(query, kind) else []
            if main and least(kind):                   # "لابتوب توشيبا": the two there are, not the keyboards for one
                main = [r for r in main if r["last_price"] >= least(kind)] or main
            if len(main) >= 3 or len(main) * 2 >= len(out) > 0 or main and least(kind) and main[0]["last_price"] >= least(kind):
                out, sure = main, True
            elif least(kind) and not main and asks_for_the_kind(query, kind):      # "لابتوب ال جي": there are only bags with that in them
                out = []
        elif not named and not self._FOR_IT.search(q := normalize_text(query)):      # "gopro", "انستا 360": the thing, not what fits it
            itself = [r for r in out if not self._FOR_IT.search(r["norm"]) or len(q) > 25 and r["norm"].startswith(q)]
            out = itself or out
        if not named:
            from .heads import only_it
            out = only_it(out, query, terms, checked=sure)      # "كرة قدم": not a bottle shaped like one
        out.sort(key=lambda r: (r["last_price"], r["key"]))     # ties in a fixed order
        if len(out) >= 6:   # and nothing at a sixth of the typical price is the same kind of product
            mid = out[len(out) // 2]["last_price"]
            exact = " ".join(normalize_text(query).split())       # its own full name was typed: never "too cheap"
            out = [r for r in out if r["last_price"] >= mid * (0.04 if sure else 0.15) or r["norm"].startswith(exact)]
        return out[:limit]

    _FITS = re.compile(r"متوافق|يناسب|مناسب|compatible|(?<![a-z])for(?![a-z])|لهاتف|لهواتف|لموبايل|لاجهزه|لجهاز|بديل|شبه اصلي|كوبي|(?<![a-z])copy(?![a-z])|(?<![\u0621-\u064a])ل ?(?=سامسونج|ايفون|هواوي|شاومي|ابل|هونر)")

    @classmethod
    def _own_make(cls, rows: list, terms) -> list:
        """"سماعة سامسونج": Samsung's, not Honor's "compatible with Samsung" (when there are Samsung's)."""
        from .arname import _FITS_ONLY
        from .catalog import _group_in
        asked, apples = " ".join(g.asked for g in terms if getattr(g, "thing", False)), any("apple" in g for g in terms)
        makers = [g for g in terms if getattr(g, "bound", False) and not getattr(g, "thing", False) and not getattr(g, "word", False)]
        if not makers:
            return rows

        def own(r) -> bool:
            t = r["norm"]
            if _FITS_ONLY.search(t) or apples and r["last_price"] < 700 and "سماع" in asked:      # nobody sells Apple's own for that
                return False
            m = cls._FITS.search(t)
            if m is None:
                return True
            said = lambda text, g: _group_in(text, g) or apples and re.search(r"ايفون|iphone", text)
            return all(_group_in(t[:m.start()], g) or (r["brand"] or "") in g and not said(t[m.start():], g) for g in makers)
        return [r for r in rows if own(r)] or rows

    _PAD = re.compile(r"(?<![\u0621-\u064a])[دذ]راع(?= ?(?:تحكم|بلاي|بلاستيشن|سوني|اكس بوكس|ps|xbox|playstation))|يد (?:ال)?تحكم|controller|gamepad|dual ?s(?:ense|hock)|دوال ?(?:سينس|شوك)|وحده تحكم")
    _NOT_A_PAD = re.compile(r"console|كونسول|slim (?:digital|disc)|digital edition|disc (?:edition|version)|استيراد|سليم اصدار|\d ?tb|\d ?gb|تيرا|batter|بطاري|charg|شاحن|شحن|"
                            r"atari|اتاري|غطاء|اغطيه|لوحده|لوحدات|لجهاز التحكم|لدعم|عصي|مستشعر|thumb|freek|cable|كابل|adapter|grips?(?![a-z])|حامل|قاعده|جراب|case|cover|skin|stand(?![a-z])|headset|(?<![a-z])hub")
    _PHONE_COVER = re.compile(r"جراب|كفر|سكرين|واقي|حمايه|(?<![a-z])(?:case|cover|screen protector)(?![a-z])")
    _FOR_IT = re.compile(r"compatible with|متوافق مع|\(copy\)|(?<![\u0621-\u064a])(?:حامل|ملحقات|عصا|قناع|جراب|كفر|شنطه|حقيبه|بطاريه|شاحن|كابل|سكرينه)(?![\u0621-\u064a])|"
                         r"(?<![a-z])(?:batter(?:y|ies)|mount|case|bag|protector|charger|cable|strap|accessor\w+|holder|tripod)(?![a-z])")
    _NOT_THE_PHONE = re.compile(r"جراب|كفر|اسكرين|سكرين|حمايه|واقي|شاحن|كابل|سماع|ساعه|شاشه|بطاريه|غطاء|حامل|"
                                r"(?<![a-z])(?:case|cover|screen|protector|charger|cable|watch|buds|battery|tab|i?pad|band|airpods)(?![a-z])|"
                                r"(?<![\u0621-\u064a])(?:ال)?(?:تاب|باد|ايباد|باند|واتش|ووتش|بودز|بادز|ايربودز|تابلت)(?![\u0621-\u064a])")
    _PHONE_LINE = re.compile(r"(?:ال)?(?:ايفون|ايفونات|جالاكسي|جالكسي|جلاكسي|ريدمي|بوكو)|iphones?|galaxy|redmi|poco")
    _COLOUR = re.compile(r"(?:ال)?(?:اسود|ابيض|ازرق|اخضر|احمر|رمادي|فضي|ذهبي|بنفسجي|موف|وردي|بينك|كحلي|بيج|برتقالي|لبني|سيلفر|جولد)|"
                         r"black|white|blue|green|red|gr[ae]y|silver|gold|purple|violet|pink|navy|beige|orange")
    _PHONE_FILLER = re.compile(r"(?<![\u0621-\u064a])(?:موبايل|تليفون|تلفون|هاتف|جوال|فون|جهاز)(?![\u0621-\u064a])|"
                               r"(?<![a-z])(?:mobile|phone|smartphone)(?![a-z])")

    # ---------- which phone a search names ----------
    def _known_phones(self) -> dict[str, list[tuple[str, str]]]:
        """Every way to write each phone the stores list, without spaces: {'s26fe': [('samsung', 's26fe')],
        '17promax': [('apple', 'iphone17promax')], 'c71': [the Realme, the Poco]}. Read again every ten minutes."""
        known, at = getattr(self, "_phone_names", ({}, 0.0))
        if known and time.time() - at < 600:
            return known
        known = {}
        for (key,) in self.con.execute("SELECT DISTINCT model_key FROM products WHERE category='mobiles' AND last_seen>=? "
                                       "AND model_key IS NOT NULL", (int(time.time()) - 60 * 86400,)).fetchall():
            brand, part = key.split("|")[0], _model_part(key)
            if not part:
                continue
            names = {part}
            short = re.sub(r"^(?:iphone|redmi(?=note)|redmi|xiaomi|honor|oppo|vivo|realme|tecno|find(?=x)|spark(?=go))", "", part)
            if re.search(r"\d", short) and re.search(r"[a-z]", short):
                names.add(short)
            if part.startswith(("fold", "flip")):
                names.add("z" + part)
            names.add(brand + part)
            if part == "noteedge" or re.match(r"[a-z]\d|gt\d", part):
                names |= {b + part for b in ("redmi", "poco") if brand == "xiaomi"}
            for n in names:
                if (brand, part) not in known.setdefault(n, []):
                    known[n].append((brand, part))
        for n, phones in known.items():                # "17 pro": the iPhone, not the Xiaomi 17 Pro or the Realme
            if len(phones) > 1 and re.fullmatch(r"\d{2}(?:pro|promax|plus|e|air)", n) and any(b == "apple" for b, _ in phones):
                known[n] = [p for p in phones if p[0] == "apple"]
        self._phone_names = known, time.time()
        return known

    _NET_WORD = re.compile(r"(?<![a-z0-9])(?:([45])\s?g|lte|volte)(?:\s*(?:lte|volte))?(?![a-z0-9])")
    _SIZE_WORD = re.compile(r"(?<![\d.a-z])(32|64|128|256|512|1024|2048)\s*(?:gb|g|جيجا ?بايت|جيجا|جيجابايت)?(?![0-9a-z\u0621-\u064a])")

    def _read_phone(self, text: str) -> Named | None:
        """What phone a text names: 'a57 256' -> samsung a57, 256. Any spelling, with or without the maker's name."""
        from .verify import _ascii_names, model_key
        t = _ascii_names(" " + text.replace("ى", "ي") + " ")
        t = re.sub(r"\b(?:iphone )(pro ?max|pro|plus|air) (\d{2})\b", r"iphone \2 \1", t)       # "ايفون برو ماكس 17"
        t = re.sub(r"(?<!\S)([asmfzxy]) (\d{1,3})(?![\d.])", r"\1\2", t)                         # "s 26"
        net = self._NET_WORD.search(t)
        net = "" if not net else "5g" if net.group(1) == "5" else "4g"
        size = self._SIZE_WORD.search(t)
        size = int(size.group(1)) if size else 0
        known = self._known_phones()
        key = model_key(None, t)
        if not key and re.search(r"(?<![a-z0-9])[asmf]\d{2}(?!\d)|(?:fold|flip) ?\d", t):     # "a57": the Samsung, unless
            key = model_key("samsung", t)                                                      # only Oppo makes one ("a78")
            makers = {b for b, _ in known.get(_model_part(key), ())}
            key = None if makers and "samsung" not in makers else key
        part = _model_part(key)
        if part and (re.search(r"[a-z]", part) and re.search(r"\d", part) or part in _NAMED_ONLY):
            return Named(((key.split("|")[0], part),), int(key.split("|")[2]) or size, net)
        # no maker's name: "17 برو ماكس", "نوت 60 برو", "x7e", "600 lite"
        words = self._SIZE_WORD.sub(" ", self._NET_WORD.sub(" ", t)).replace("+", " plus ").split()
        whole = [w for w in words if not self._COLOUR.fullmatch(w)]
        phones = known.get("".join(whole)) if whole and len("".join(whole)) >= 2 else None
        return Named(tuple(phones), size, net) if phones else None

    def _phone_words(self, query: str) -> tuple[list[str], Named | None]:
        """A search's words, and the phone it names (None: it names none, or something for one)."""
        from .catalog import normalize_text
        from .spellings import split_glued
        q = split_glued(normalize_text(query))
        q = re.sub(r"(?<!\d)([12])\s*(?:tb|تيرا ?بايت|تيرا)(?![0-9a-z\u0621-\u064a])", lambda m: str(int(m.group(1)) * 1024), q)
        q = re.sub(r"(?<=\d)\s*(?:f e|fan edition|فان (?:اديشن|ايديشن))(?![a-z\u0621-\u064a])", " fe", q)
        q = self._SIZE_WORD.sub(r"\1", q)                      # "256 جيجا": the number says it
        q = re.sub(r"(?:galaxy ?)?(?<![a-z\u0621-\u064a])(?:z|زد) ?(?=fold|flip|فولد|فليب)", "", q)
        q = re.sub(r"(?:ال)?جيل ال(خامس|رابع)", lambda m: "5g" if m.group(1) == "خامس" else "4g", q)
        q = re.sub(r"(?<![\u0621-\u064a])(?:فايف|خمسه|5) ?جي(?![\u0621-\u064a])", "5g", q)
        q = re.sub(r"(?<![\u0621-\u064a])(?:فور|اربعه|4) ?جي(?![\u0621-\u064a])", "4g", q)
        if self._NOT_THE_PHONE.search(q):
            return [], None
        words = self._PHONE_FILLER.sub(" ", q).split()
        return words, self._read_phone(" ".join(words))

    def _other_sizes(self, query: str, max_age: int, strict: bool = True) -> list:
        """The phone a search names, in the sizes and networks it does come in."""
        words, named = self._phone_words(query)
        if not named or not (named.size or named.net):
            return []
        text = " ".join(words)
        for less in (self._SIZE_WORD.sub(" ", text), self._NET_WORD.sub(" ", text), self._NET_WORD.sub(" ", self._SIZE_WORD.sub(" ", text))):
            if less.strip() and (rows := self._phone_rows(less, max_age, strict)):
                return rows
        return []

    def missing_phone(self, query: str, rows) -> tuple[str, int] | None:
        """The search names a phone, and none of these results is it: ("size", 512) when it's that phone in other sizes,
        ("net", 5) when it's its other version, ("model", 512 or 0) when they are other phones (the S26 FE for an "S26")."""
        _, named = self._phone_words(query)
        rows = [r for r in rows if _model_part(r["model_key"])]          # the ones whose title could be read
        if not named or not rows or any(r["category"] != "mobiles" for r in rows):
            return None
        same = [r for r in rows if named.is_it(r["model_key"])]
        if not same:
            return "model", named.size
        sizes = {r["model_key"].split("|")[2] for r in same} - {"0", ""}
        if named.size and sizes and str(named.size) not in sizes:
            return "size", named.size
        return ("net", int(named.net[0])) if named.net and not _of_net(same, named.net) else None

    def _only_a_phone(self, query: str, named: Named) -> bool:
        """Nothing in the search but the phone: "16 برو", not "x5c godox"."""
        from .catalog import BRANDS, normalize_text
        from .verify import _ascii_names
        parts = "".join(b + p for b, p in named.phones) + "galaxy"
        words = self._SIZE_WORD.sub(" ", self._NET_WORD.sub(" ", " ".join(self._phone_words(query)[0])))
        words = _ascii_names(f" {words} ").replace("+", " plus ").split()
        makers = {n for b, _ in named.phones for n in normalize_text(" ".join(BRANDS.get(b, []))).split()}
        return all(self._COLOUR.fullmatch(w) or w in parts or w in makers for w in words)

    def _its_family(self, named: Named, max_age: int) -> list:
        """The phones with the same number: the iPhone 16 and 16 Plus for a "16 Pro" nobody sells."""
        out = []
        for brand, part in named.phones:
            if stem := re.match(r"[a-z]*\d+", part):
                out += [r for r in self.con.execute(
                    "SELECT * FROM products INDEXED BY idx_products_model WHERE category='mobiles' AND last_seen>=? AND model_key>=? "
                    "AND model_key<?", (int(time.time()) - max_age, f"{brand}|{stem.group(0)}", f"{brand}|{stem.group(0)}\uffff")).fetchall()
                    if not _model_part(r["model_key"])[len(stem.group(0)):][:1].isdigit()]
        return out

    def _phone_rows(self, query: str, max_age: int, strict: bool = True) -> list:
        """The phones of the model a search names ("ايفون17 بروماكس", "a57 256 اسود"), by the model key every
        store's title was read into: the words may be written any way. Other words (a colour) must be in the title."""
        from .catalog import matches, query_terms
        from .verify import _ascii_names
        words, named = self._phone_words(query)
        if not named:
            return []
        rows, since = [], int(time.time()) - max_age
        for brand, part in named.phones:
            rows += [r for r in self.con.execute(
                "SELECT * FROM products INDEXED BY idx_products_model WHERE category='mobiles' AND last_seen>=? "
                "AND model_key>=? AND model_key<?", (since, f"{brand}|{part}", f"{brand}|{part}\uffff")).fetchall()
                if _model_part(r["model_key"]) == part and (not named.size or r["model_key"].split("|")[2] == str(named.size))]
        rows = _of_net(rows, named.net)
        # words the model didn't use: a colour, the RAM
        rest = [w for i, w in enumerate(words) if not self._NET_WORD.fullmatch(w)
                and self._read_phone(" ".join(words[:i] + words[i + 1:])) == named]
        brands = {w for b, _ in named.phones for g in query_terms(b) for w in g} | {b for b, _ in named.phones}
        parts = "".join(p for _, p in named.phones)            # "find x10": "x10" says it all, but "find" isn't a colour
        rest = [w for w in rest if w not in brands and _ascii_names(f" {w} ").replace(" ", "") not in parts]
        if rest and rows and strict:
            terms = query_terms(" ".join(rest))
            found = [r for r in rows if matches(r["title"], terms, r["norm"])]
            if not found and all(self._COLOUR.fullmatch(w) for w in rest):
                return rows                            # nobody sells (or names) that colour: the phone itself
            rows = found
        return rows

    def _refile_phones(self) -> None:
        """Once: phones that sat under "أخرى" (a maker's name spelled another way, "(8/256)" without a unit) join the
        phones, and cases, bags and programs that sat with the phones leave them."""
        from .catalog import (is_accessory_title, is_tablet_title, looks_like_brand_phone, normalize_brand,
                              section_for, too_cheap_for_a_phone)
        from .verify import product_key
        since = int(time.time()) - 14 * 86400
        for r in self.con.execute("SELECT key, title, brand, category, last_price FROM products "
                                  "WHERE last_seen>=? AND last_price>=1500 AND category<>'mobiles'", (since,)).fetchall():
            if is_tablet_title(r["title"]):
                continue
            brand = normalize_brand(r["brand"], r["title"])
            if looks_like_brand_phone(brand, r["title"], r["last_price"]):
                self.con.execute("UPDATE products SET brand=?, category='mobiles', model_key=? WHERE key=?",
                                 (brand, product_key(brand, r["title"], "mobiles"), r["key"]))
        for r in self.con.execute("SELECT key, title, brand, category, last_price FROM products "
                                  "WHERE category='mobiles'").fetchall():
            brand = normalize_brand(r["brand"], r["title"])
            if is_accessory_title(r["title"]) or too_cheap_for_a_phone(brand, r["last_price"] or 0):
                cat = section_for(r["title"], None) or "أخرى"
                self.con.execute("UPDATE products SET brand=?, category=?, model_key=? WHERE key=?",
                                 (brand, cat, product_key(brand, r["title"], cat), r["key"]))
            else:                                             # "12-256" and "1T/16" are read now
                key = product_key(brand, r["title"], "mobiles")
                self.con.execute("UPDATE products SET brand=?, model_key=? WHERE key=?", (brand, key, r["key"]))
        self.con.commit()

    @staticmethod
    def _of_the_kind(rows: list, words: str) -> list:
        """A section holds several things: without the printers for "لابتوب", the dishwashers for "غسالة", and with
        iPads only for "ايباد". A title that says no kind at all ("Dell Inspiron 5400") stays."""
        from .arname import asks_for_the_kind, is_kind
        from .catalog import normalize_text, query_terms
        from .spellings import GROUPS, _PHRASE, _WHERE
        kind = next((g for g in query_terms(words) if getattr(g, "thing", False)), None)
        if kind is None or not asks_for_the_kind(words, kind):
            return rows
        # what was typed, not the group: "لابتوب" lists MacBooks among its names too
        apple = re.search(r"ايباد|اي باد|ipad|ماك ?بوك|macbook|ايربودز|اير بودز|airpods", normalize_text(words))

        def named(title: str) -> bool:
            return any(GROUPS[_WHERE[m.group(1)]][2] for m in _PHRASE.finditer(" ".join(normalize_text(title).split()[:12])))
        def another_maker(title: str) -> bool:        # "Pipetto iPad Pro 13 Origami": a cover's maker comes first
            first = re.match(r"\W*([a-z][a-z0-9]+)", title.lower())
            return bool(apple and first and first.group(1) not in ("apple", "ipad", "macbook", "airpods", "renewed", "new"))
        main = [r for r in rows if not another_maker(r["title"]) and is_kind(r["title"], kind, words) or (not apple and not named(r["title"]))]
        return main if len(main) >= 3 or apple else rows      # no MacBook that cheap: say so, not its covers

    def budget_search(self, words: str, low: float | None, high: float | None, stores: list[str] | None = None,
                      max_age: int = 3 * 86400, score=None) -> tuple[str | None, list[dict]]:
        """What can I get for this money? -> (section, one entry per model: its cheapest offer + store count).

        A section word ("موبايل", "لابتوب", "ثلاجة") limits to that section; the other words must be
        in the title. Same model on several stores = one entry, so the list shows real choices."""
        from .catalog import is_part, matches, query_terms, section_for
        from .query import split_section
        section, rest_text = split_section(words)
        self._base_median = {}                   # fresh for every search
        rest = rest_text.split()
        terms = query_terms(rest_text)
        # a kind of product was named: what a plain search for it finds, within the money. (The section alone gave
        # oven mats and hobs for "ميكروويف تحت 5000".)
        named = section != "mobiles" and any(getattr(g, "thing", False) for g in query_terms(words))
        found = self.search(words, max_age, limit=100000) if named else []
        sql = "SELECT * FROM products WHERE last_seen>=?"
        args: list = [int(time.time()) - max_age]
        if low is not None:
            sql += " AND last_price>=?"
            args.append(low)
        if high is not None:
            sql += " AND last_price<=?"
            args.append(high)
        if section:
            sql += " AND category=?"
            args.append(section)
        elif not terms:
            return None, []                          # "تحت 5000" of everything: too broad to be useful
        if stores:
            sql += f" AND store IN ({','.join('?' for _ in stores)})"
            args += stores
        if found:
            rows = [r for r in found if (low is None or r["last_price"] >= low) and (high is None or r["last_price"] <= high)
                    and (not stores or r["store"] in stores)]
            terms = []
        elif not named and (phone := self._phone_rows(words, max_age)):      # "s26 fe تحت 40 الف": that phone
            rows = [r for r in phone if (low is None or r["last_price"] >= low) and (high is None or r["last_price"] <= high)
                    and (not stores or r["store"] in stores)]
            terms = []
        else:
            if terms and not section:                # one word of it in the index first, not all 170,000 titles
                rows = [r for r in self._maybe(terms, max_age) if (low is None or r["last_price"] >= low)
                        and (high is None or r["last_price"] <= high) and (not stores or r["store"] in stores)]
            else:
                rows = self.con.execute(sql, args)
            rows = [r for r in rows if not terms or matches(r["title"], terms, r["norm"])]
        if terms:
            rows = same_model_only(rows, rest_text)
        wanted = self._brand_in(re.sub(r"\d\s*hp\b", " ", rest_text, flags=re.I))      # "2.25 hp" isn't the maker HP
        if wanted:          # "سامسونج": a Tecno in "Galaxy Black" or an Adidas "Galaxy" shoe is not Samsung
            from .catalog import BRANDS, normalize_brand, normalize_text
            # a store's own brand field can be wrong (Raya: "tecno" on a Hisense washer) or the maker's other name
            # (Soundcore for Anker): the name in the title is enough
            names = [f" {normalize_text(n)} " for n in BRANDS.get(wanted, [])]
            rows = [r for r in rows if normalize_brand(r["brand"], r["title"]) in (wanted, None, "")
                    or any(n in " " + " ".join(normalize_text(r["title"]).split()) + " " for n in names)]
        from .query import main_item_pattern
        main_rx = None if found else main_item_pattern(words)
        if main_rx:                                # "لابتوب": laptops, not the drives and mice of that section
            rows = [r for r in rows if re.search(main_rx, r["title"], re.I)]
        if not found and not is_part(" ".join(rest)):            # a fridge budget is for fridges, not fridge shelves
            rows = [r for r in rows if not is_part(r["title"])]
        if section and section != "mobiles" and not found:       # the store filed a TV under laptops: the title says otherwise
            from .query import names_other_section
            rows = [r for r in rows if not names_other_section(r["title"], section)]
        if section != "mobiles":
            rows = self._of_the_kind(rows, words)
        if section and not found and len(rows) >= 8:             # food bags in the fridge section
            prices = sorted(r["last_price"] for r in rows)
            floor = prices[len(prices) // 2] * 0.08
            rows = [r for r in rows if r["last_price"] >= floor]
        if not rows and not named and words.strip():     # the plain search knows more ways to write it ("شاومي redmi 6.77 inch")
            rows = [r for r in self.search(words, max_age, limit=100000) if (low is None or r["last_price"] >= low)
                    and (high is None or r["last_price"] <= high) and (not stores or r["store"] in stores)]
        if not section and not named and any(r["category"] != "mobiles" for r in rows):
            from .query import asks_for_an_add_on
            if not asks_for_an_add_on(words):            # "A57 تحت 15000": the phone, not its cases
                top = self.search(words, max_age, limit=5)
                if top and all(r["category"] == "mobiles" for r in top):
                    rows = [r for r in rows if r["category"] == "mobiles"]
        scored = {}
        if score:            # e.g. the monthly payment: rows without one drop out, the lowest one stands for the model
            scored = {r["key"]: score(r) for r in rows}
            rows = [r for r in rows if scored[r["key"]] is not None]
        rows = [r for r in rows if not self._suspiciously_cheap(r)]
        rank = (lambda r: (scored[r["key"]], r["last_price"])) if score else (lambda r: r["last_price"])
        models: dict[str, dict] = {}
        for r in rows:
            mk = r["model_key"] or r["key"]
            if "|0" in mk:             # no storage in its name: the same words in the same store are one choice, not
                mk += "@" + r["store"]     # three lines of "Samsung Galaxy S26 · Noon"
            m = models.get(mk)
            if m is None:
                models[mk] = {"row": r, "stores": {r["store"]}}
            else:
                m["stores"].add(r["store"])
                if rank(r) < rank(m["row"]):
                    m["row"] = r
        out = list(models.values())
        # the most you can get for the money first: the dearest models still in the budget
        out.sort(key=lambda m: -m["row"]["last_price"] if high is not None else m["row"]["last_price"])
        return section, out

    def card_months(self, row, bank: str | None) -> int | None:
        """How many months this listing splits into at 0%: the user's card's length when the offer lists banks
        (None when their bank isn't on it), else the offer's longest."""
        from . import installments
        plan = self.installment(row)
        if not plan:
            return None
        if bank and installments.providers_of(plan):
            return installments.bank_months(plan, bank)
        mine = installments.bank_months(plan, bank)
        if mine:
            return mine
        if bank and installments.not_the_card(plan, bank):
            return None              # "بنك مصر" only and the card is another bank's, or a company (فاليو), not a card
        return plan[1]

    def monthly_search(self, words: str, monthly: float, bank: str | None = None, stores: list[str] | None = None
                       ) -> tuple[str, list[dict]]:
        """'موبايل قسطه 2000 في الشهر' -> (the words searched, models whose 0% monthly payment fits, dearest first)."""
        from .query import split_section
        if not split_section(words or "")[0]:
            words = ("موبايل " + (words or "")).strip()   # "سامسونج قسطه 3000": its phones, not its TVs

        def score(r):
            m = self.card_months(r, bank)
            return r["last_price"] / m if m and r["last_price"] / m <= monthly + 0.5 else None
        _, models = self.budget_search(words, None, monthly * 36, stores, score=score)
        models.sort(key=lambda m: -m["row"]["last_price"])
        return words, models

    def longer_installments(self, since: int, limit: int = 6) -> list[tuple]:
        """(product row, months before, months now) for phones whose 0% plan got longer since then, one per model,
        the longest jump first; only ones still on sale with that plan."""
        out, seen = [], set()
        for key, before, after in self.con.execute(
                "SELECT key, MIN(before), MAX(after) FROM inst_events WHERE ts>=? GROUP BY key "
                "ORDER BY MAX(after) - MIN(before) DESC", (since,)):
            r = self.product(key)
            if r is None or r["category"] != "mobiles" or r["last_seen"] < since:
                continue
            plan = self.installment(r)
            mk = r["model_key"] or key
            if not plan or plan[1] < after or mk in seen:
                continue
            seen.add(mk)
            out.append((r, before, after))
            if len(out) == limit:
                break
        return out

    def log_search(self, query: str, chat_id: int, now: int | None = None) -> None:
        """Remember a search that found something (one per person per day), without who made it."""
        import hashlib
        import secrets
        from .catalog import normalize_text
        q = " ".join(normalize_text(query).split())[:60]
        if len(q) < 2:
            return
        salt = self.meta_get("search_salt")
        if not salt:
            salt = secrets.token_hex(16)
            self.meta_set("search_salt", salt)
        who = hashlib.sha256(f"{salt}:{chat_id}".encode()).hexdigest()[:12]
        day = time.strftime("%Y-%m-%d", time.gmtime(now or time.time()))
        self.con.execute("INSERT OR IGNORE INTO searches(q, day, who) VALUES(?,?,?)", (q, day, who))
        self.con.commit()

    def trending(self, days: int = 7, limit: int = 10, now: int | None = None) -> list[tuple[str, int]]:
        """[(search words, how many person-days)] most searched first."""
        since = time.strftime("%Y-%m-%d", time.gmtime((now or time.time()) - days * 86400))
        return [(q, n) for q, n in self.con.execute(
            "SELECT q, COUNT(*) n FROM searches WHERE day>=? GROUP BY q ORDER BY n DESC, MAX(day) DESC LIMIT ?",
            (since, limit))]

    TIERS = (1000, 1500, 2000, 2500, 3000, 4000, 5000, 7000)

    def installment_map(self, bank: str | None = None, stores: list[str] | None = None, per_tier: int = 2,
                        tiers: tuple = ()) -> list[tuple[int, list[dict]]]:
        """/taqseet: for each monthly amount, the strongest phones (dearest) whose 0% payment is above the tier
        below and within this one. One entry per model, its lowest monthly offer."""
        def score(r):
            m = self.card_months(r, bank)
            return r["last_price"] / m if m else None
        _, models = self.budget_search("موبايل", None, None, stores, score=score)
        for m in models:
            m["months"] = self.card_months(m["row"], bank)
            m["monthly"] = m["row"]["last_price"] / m["months"]
        out, low = [], 0
        for tier in tiers or self.TIERS:
            inside = [m for m in models if low < m["monthly"] <= tier]
            inside.sort(key=lambda m: -m["row"]["last_price"])
            if inside:
                out.append((tier, inside[:per_tier]))
            low = tier
        return out

    def _suspiciously_cheap(self, r) -> bool:
        """Under half what the same model usually costs (any storage, any store): used, a part, or a wrong listing."""
        from .verify import below_flagship_floor
        mk = r["model_key"]
        if not mk:
            return False
        if r["category"] == "mobiles" and below_flagship_floor(mk, r["last_price"]):
            return True
        base = "|".join(mk.split("|")[:2])
        cache = self.__dict__.setdefault("_base_median", {})
        if base not in cache:
            since = int(time.time()) - 14 * 86400
            v = sorted(x[0] for x in self.con.execute(
                "SELECT last_price FROM products INDEXED BY idx_products_model WHERE model_key=? AND last_seen>=? UNION ALL "
                "SELECT last_price FROM products INDEXED BY idx_products_model WHERE model_key>=? AND model_key<? AND last_seen>=?",
                (base, since, base + "|", base + "|\uffff", since)))
            cache[base] = v[len(v) // 2] if len(v) >= 3 else None
        median = cache[base]
        return bool(median) and r["last_price"] < median * 0.5

    @staticmethod
    def _brand_in(text: str) -> str | None:
        from .catalog import BRANDS, normalize_text
        t = " " + " ".join(normalize_text(text or "").split()) + " "
        for brand, names in BRANDS.items():
            if any(f" {normalize_text(n)} " in t for n in names):
                return brand
        return None

    def _read_words(self, texts) -> None:
        """The words the stores use and how often, for corrected(). A second for 130,000 names: in a thread's hands."""
        from collections import Counter
        from .catalog import BRANDS, _TOKEN, normalize_text
        counts: Counter = Counter()
        for text in texts:
            counts.update(_TOKEN.findall(text))
        vocab = {t: n for t, n in counts.items() if n >= 3 and len(t) >= 3 and not any(c.isdigit() for c in t)}
        brands = {normalize_text(w) for words in BRANDS.values() for w in words if " " not in w}
        for b in brands:
            vocab.setdefault(b, 3)
        self._vocab, self._brands, self._vocab_at = vocab, brands, time.time()

    def corrected(self, query: str) -> str | None:
        """'سامسنج A57' -> 'سامسونج a57': each unknown word swapped for the closest word the stores use.
        None when nothing needed (or could be) corrected."""
        import difflib
        from .catalog import normalize_text
        known = getattr(self, "_names", None) is not None and getattr(self, "_vocab", None)     # load_names() keeps them
        if not known and time.time() - getattr(self, "_vocab_at", 0) > 3600:
            self._read_words("\n".join(r[0] or "" for r in rows) for rows in _slices(self.con.execute(
                "SELECT norm FROM products WHERE last_seen>=?", (int(time.time()) - 7 * 86400,)).fetchall(), 2000))
        out, changed = [], False
        for tok in normalize_text(query).split():
            if len(tok) < 4 or any(c.isdigit() for c in tok) or tok in self._vocab:
                out.append(tok)
                continue
            # closest first; on a tie a brand, then the word the stores use most ("شاومي" over "مشاوي")
            near = difflib.get_close_matches(tok, list(self._vocab), n=8, cutoff=0.72)
            scored = []
            for w in near:
                ratio = difflib.SequenceMatcher(None, tok, w).ratio()
                is_brand = w in self._brands
                if ratio >= 0.8 or (is_brand and ratio >= 0.72):
                    scored.append((round(ratio, 2), is_brand, self._vocab.get(w, 0), w))
            if scored:
                out.append(max(scored)[3])
                changed = True
            else:
                out.append(tok)
        return " ".join(out) if changed else None

    def weekly_changes(self, days: int = 7, stores: list[str] | None = None) -> dict:
        """The week in prices: real drops (lowest in 30 days, well below the week's high), rises, and which
        store was cheapest for the most models. One line per model (or per product without one)."""
        now = int(time.time())
        week, month = now - days * 86400, now - 30 * 86400
        q = """SELECT p.*, MAX(h.price) AS wk_high, MIN(h.price) AS wk_low,
                      (SELECT MIN(price) FROM prices WHERE key=p.key AND ts>=?) AS mo_low,
                      (SELECT price FROM prices WHERE key=p.key AND ts<=? ORDER BY ts DESC LIMIT 1) AS before
               FROM products p JOIN prices h ON h.key=p.key AND h.ts>=?
               WHERE p.last_seen>=? AND p.last_price>=300 GROUP BY p.key"""
        con = self.reader()                 # a few seconds over the whole week: on its own connection, nobody waits
        try:
            rows = con.execute(q, (month, week, week, now - 2 * 86400)).fetchall()
        finally:
            if con is not self.con:
                con.close()
        if stores:
            rows = [r for r in rows if r["store"] in stores]
        from .catalog import is_part
        base = lambda k: k.replace("5g|", "|") if k else k      # "x7d5g" and "x7d" sold side by side
        floor: dict[str, float] = {}                            # cheapest now, per model, any store
        for r in rows:
            mk = base(r["model_key"])
            if mk and not mk.endswith("|0"):
                floor[mk] = min(floor.get(mk, r["last_price"]), r["last_price"])
        drops, rises, best = {}, {}, {}
        for r in rows:
            if is_part(r["title"], r["norm"]):          # the stored normalized title: 2 s less on 70k rows
                continue
            ident = r["model_key"] or r["key"]
            price, high = r["last_price"], r["wk_high"]
            if high and price <= high * 0.9 and price <= (r["mo_low"] or price) + 0.5:
                first, last = self.con.execute(
                    "SELECT MIN(ts), MAX(ts) FROM prices WHERE key=? AND ts>=? AND price>=?",
                    (r["key"], week, high * 0.98)).fetchone()
                if not first or last - first < 12 * 3600:
                    continue                  # the high price only flashed by: not a real "was"
                cheapest = floor.get(base(r["model_key"]))
                if cheapest and (high > cheapest * 1.25 or price > cheapest * 1.05):
                    continue                  # "was" inflated against other stores, or still dearer than them
                pct = (high - price) / high * 100
                if ident not in drops or pct > drops[ident][0]:
                    drops[ident] = (pct, r, high)
            before = r["before"]
            if before and price >= before * 1.08:
                pct = (price - before) / before * 100
                if ident not in rises or pct > rises[ident][0]:
                    rises[ident] = (pct, r, before)
            if r["model_key"] and not r["model_key"].endswith("|0"):
                cur = best.get(r["model_key"])
                if cur is None or price < cur[0]:
                    best[r["model_key"]] = (price, r["store"], r["category"] == "mobiles")
        def tally(phones: bool):
            wins: dict[str, int] = {}
            n = 0
            for _, store, is_phone in best.values():
                if phones and not is_phone:
                    continue
                n += 1
                wins[store] = wins.get(store, 0) + 1
            return sorted(wins.items(), key=lambda kv: -kv[1]), n
        wins, models = tally(False)
        wins_m, models_m = tally(True)
        return {"drops": sorted(drops.values(), key=lambda x: -x[0]),
                "rises": sorted(rises.values(), key=lambda x: -x[0]),
                "wins": wins, "models": models, "wins_phones": wins_m, "models_phones": models_m}

    def new_models(self, days: int = 14, min_stores: int = 2, mature_days: int = 10) -> list[dict]:
        """Phone models that showed up in the market lately: first seen by us at most `days` ago, in at least
        `min_stores` stores now. Nothing until the database is `mature_days` old, and only models first seen
        after that, so a store we are still discovering doesn't look like a launch."""
        from .catalog import PHONE_BRANDS, is_part
        now = int(time.time())
        start = self.con.execute("SELECT MIN(first_seen) FROM products").fetchone()[0]
        if not start or now - start < mature_days * 86400:
            return []
        since = max(now - days * 86400, start + mature_days * 86400)
        groups: dict[str, dict] = {}
        first: dict[str, int] = {}
        recent = now - 2 * 86400
        for r in self.con.execute("SELECT * FROM products WHERE model_key IS NOT NULL"):
            parts = r["model_key"].replace("5g|", "|").split("|")
            if len(parts) < 3:
                continue
            base = f"{parts[0]}|{parts[1]}"
            first[base] = min(first.get(base, r["first_seen"] or now), r["first_seen"] or now)
            if (r["category"] != "mobiles" or (r["last_seen"] or 0) < recent or (r["last_price"] or 0) < 2500
                    or parts[2] == "0" or parts[0] not in PHONE_BRANDS or is_part(r["title"])):
                continue
            g = groups.setdefault(base, {"stores": set(), "low": None})
            g["stores"].add(r["store"])
            if g["low"] is None or r["last_price"] < g["low"]["last_price"]:
                g["low"] = r
        out = [{"base": base, "first": first[base], "stores": sorted(g["stores"]), "row": g["low"]}
               for base, g in groups.items() if first[base] >= since and len(g["stores"]) >= min_stores]
        return sorted(out, key=lambda x: -x["first"])

    def storage_tip(self, row, stores: list[str] | None = None, max_extra: float = 0.10) -> dict | None:
        """The next bigger storage of the same phone, when it costs at most `max_extra` more than this one."""
        mk = row["model_key"] or ""
        parts = mk.split("|")
        if row["category"] != "mobiles" or len(parts) < 3 or not parts[2].isdigit() or parts[2] == "0":
            return None
        size, price = int(parts[2]), row["last_price"]
        suffix = "|".join(parts[3:])
        best = None
        for r in self.con.execute(
                "SELECT * FROM products INDEXED BY idx_products_model WHERE model_key>=? AND model_key<? AND last_seen>=? "
                "AND last_price>0", (f"{parts[0]}|{parts[1]}|", f"{parts[0]}|{parts[1]}|\uffff", int(time.time()) - 3 * 86400)):
            p2 = r["model_key"].split("|")
            if len(p2) < 3 or not p2[2].isdigit() or int(p2[2]) <= size or "|".join(p2[3:]) != suffix:
                continue
            if stores and r["store"] not in stores:
                continue
            if best is None or (int(p2[2]), r["last_price"]) < (int(best["model_key"].split("|")[2]), best["last_price"]):
                best = r
        if best is None or best["last_price"] > price * (1 + max_extra):
            return None
        return {"row": best, "size": int(best["model_key"].split("|")[2]), "extra": best["last_price"] - price}

    def installment(self, row) -> tuple[str, int] | None:
        """The interest-free plan for this listing: its own, or its store's phone plans (2B, XPRS, Jumia...),
        read from the store's product pages in the last 3 days."""
        from . import installments
        own = installments.decode(row["inst"] if "inst" in row.keys() else None)
        if own:                                    # an offer nobody read for 3 days may have ended
            return own if time.time() - row["last_seen"] < 3 * 86400 else None
        if row["category"] != "mobiles":
            return None
        known = self._inst_policy()
        if row["store"] == "jumia" and row["last_price"] < 500:
            return None                            # the smallest order Jumia splits
        page = f"page:{row['store']}:{self.page_ref(row)}"
        if page in known and not known[page]:
            return None                            # its own page was read: nothing without interest there
        pol = known.get(page) or known.get(row["store"])
        if not pol:                                # read, and nothing there without interest: not the older hand-read plan
            return None if row["store"] in known else installments.checked(row["store"], time.time())
        if isinstance(pol, str):
            return installments.decode(pol)
        return (pol[0], int(pol[1]), tuple(pol[2]) if len(pol) > 2 and pol[2] else (int(pol[1]),),
                tuple(tuple(x) for x in pol[3]) if len(pol) > 3 and pol[3] else ())     # a record of an older copy

    def _inst_policy(self) -> dict:
        now = time.time()
        cache = getattr(self, "_inst_cache", None)
        if cache and now - cache[0] < 600:
            return cache[1]
        pol = {}
        for k, v in self.con.execute("SELECT key, value FROM meta WHERE key LIKE 'inst:%'"):
            try:
                d = json.loads(v)
            except ValueError:
                continue
            if "plan" in d and now - d.get("at", 0) < 3 * 86400:
                pol[k[5:]] = d.get("text") or d["plan"]
        self._inst_cache = (now, pol)
        return pol

    @staticmethod
    def page_ref(row) -> str:
        """Colours of one phone share their plans; a phone whose size is unknown goes by its own page."""
        mk = row["model_key"] or ""
        return row["key"] if not mk or re.search(r"\|0(\||$)", mk) else mk

    def pages_to_read(self, store: str, older_than: int = 20 * 3600, limit: int = 20) -> list:
        """Phones of this store whose plans were not read lately: never read first, then those most stores sell."""
        now, read, out = time.time(), {}, {}
        for k, v in self.con.execute("SELECT key, value FROM meta WHERE key LIKE ?", (f"inst:page:{store}:%",)):
            try:
                read[k.split(":", 3)[3]] = json.loads(v).get("at", 0)
            except ValueError:
                continue
        for r in self.con.execute(
                "SELECT p.*, (SELECT COUNT(DISTINCT o.store) FROM products o WHERE o.model_key=p.model_key AND o.last_seen>=?) n "
                "FROM products p WHERE p.store=? AND p.category='mobiles' AND p.oos_at IS NULL AND p.last_seen>=? "
                "ORDER BY p.last_seen DESC", (int(now) - 2 * 86400, store, int(now) - 2 * 86400)):
            ref = self.page_ref(r)
            if now - read.get(ref, 0) > older_than:
                out.setdefault(ref, r)
        return sorted(out.values(), key=lambda r: (read.get(self.page_ref(r), 0), -r["n"], -r["last_price"]))[:limit]

    def set_page_installment(self, row, plan) -> None:
        self.set_store_installment(f"page:{row['store']}:{self.page_ref(row)}", plan)

    def set_store_installment(self, store: str, plan) -> None:
        from . import installments
        self.meta_set(f"inst:{store}", json.dumps({"at": int(time.time()), "plan": list(plan) if plan else None,
                                                   "text": installments.encode(plan)}, ensure_ascii=False))
        self._inst_cache = None

    def set_plan_table(self, store: str, table: list) -> None:
        """A store's own table of plans without interest: (provider, months, smallest price). Every copy gets it."""
        self.meta_set(f"inst:plans:{store}", json.dumps({"at": int(time.time()), "table": table}, ensure_ascii=False))

    def plan_table(self, store: str) -> tuple | None:
        """(when it was read, the table), or None when nobody read it."""
        try:
            d = json.loads(self.meta_get(f"inst:plans:{store}", "") or "{}")
            return (d["at"], [(str(n), int(m), float(least)) for n, m, least in d["table"]]) if d else None
        except (ValueError, KeyError, TypeError):
            return None

    def model_keys(self, row) -> list[str]:
        """Every listing of the same model (any store) when its model is known, else just this one."""
        mk = row["model_key"]
        if not mk or "|0" in mk:
            return [row["key"]]
        return [r[0] for r in self.con.execute("SELECT key FROM products WHERE model_key=?", (mk,))] or [row["key"]]

    def price_verdict(self, keys: list[str], price: float, days: int = 60, min_days: int = 5) -> str | None:
        """Is this a good price, compared with the cheapest price on each of the last `days` days?
        None until there are `min_days` days of history (never a verdict from a few hours of data)."""
        if not keys:
            return None
        daily = self.daily_lows(keys, days)
        if len(daily) < min_days:
            return None
        low, high = min(daily), max(daily)
        n = len(daily)
        cheaper_days = sum(1 for p in daily if p < price - 0.5)
        if price <= low * 1.005:
            return f"🟢 ده أقل سعر في آخر {count(n, 'd')}"
        if high > low * 1.03 and cheaper_days / n <= 0.25:
            return f"🟢 سعر كويس: أرخص من معظم آخر {count(n, 'd')} (أقل سعر كان {low:,.0f})"
        if high > low * 1.03 and cheaper_days / n >= 0.75:
            return f"🔴 أغلى من العادي: في آخر {count(n, 'd')} كان بيوصل لـ {low:,.0f}، لو مش مستعجل استنى"
        return f"🟡 سعره عادي: في آخر {count(n, 'd')} كان بين {low:,.0f} و {high:,.0f}"

    def daily_lows(self, keys: list[str], days: int) -> list[float]:
        """The cheapest price of these listings on each day of the last `days` that any of them was known,
        holding each listing's price from one recorded point to the next (flat stretches keep only their ends)."""
        now = int(time.time())
        start = now - days * 86400
        q = ",".join("?" for _ in keys)
        rows = self.con.execute(
            f"""SELECT key, price, ts FROM prices WHERE key IN ({q}) AND ts>=?
                UNION ALL SELECT key, price, MAX(ts) FROM prices WHERE key IN ({q}) AND ts<? GROUP BY key
                ORDER BY ts""", [*keys, start, *keys, start]).fetchall()
        last = dict(self.con.execute(f"SELECT key, last_seen FROM products WHERE key IN ({q})", keys).fetchall())
        seen = {r[0]: int(last.get(r[0]) or now) for r in rows}
        lows: dict[int, float] = {}
        series: dict[str, list] = {}
        for k, price, ts in rows:
            series.setdefault(k, []).append((max(ts, start), price))
        for k, pts in series.items():
            for i, (ts, price) in enumerate(pts):
                end = pts[i + 1][0] if i + 1 < len(pts) else max(seen.get(k, ts), ts)
                for d in range(ts // 86400, end // 86400 + 1):
                    lows[d] = min(lows.get(d, price), price)
        return [lows[d] for d in sorted(lows)]

    def price_stats(self, keys: list[str], since: int) -> dict:
        """Average and lowest price over a period for a set of products."""
        if not keys:
            return {}
        q = ",".join("?" for _ in keys)
        row = self.con.execute(
            f"SELECT AVG(price), MIN(price), COUNT(*) FROM prices WHERE key IN ({q}) AND ts>=?",
            [*keys, since]).fetchone()
        low = self.con.execute(
            f"SELECT key, price, ts FROM prices WHERE key IN ({q}) ORDER BY price LIMIT 1", keys).fetchone()
        return {"avg": row[0], "min": row[1], "points": row[2],
                "all_time_low": low["price"] if low else None, "low_ts": low["ts"] if low else None,
                "low_key": low["key"] if low else None}

    def prune(self, keep_days: int = KEEP_DAYS) -> None:
        """Drop very old history and products gone from the stores, so the shared database stays small."""
        now = int(time.time())
        cut = now - keep_days * 86400
        delete_in_steps(self.con, "prices", "ts<?", (cut,))
        delete_in_steps(self.con, "products", "(last_seen<? OR (category<>'mobiles' AND last_seen<?)) "
                        "AND key NOT IN (SELECT key FROM watches)", (cut, now - GONE_DAYS * 86400))
        delete_in_steps(self.con, "prices", "key NOT IN (SELECT key FROM products)")
        self.con.execute("DELETE FROM alerts WHERE ts<?", (cut,))
        self.con.commit()
        compact_history(self.con)

    def product(self, key: str) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM products WHERE key=?", (key,)).fetchone()

    # ---------- small key/value state ----------
    def meta_get(self, key: str, default: str = "") -> str:
        self.con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        row = self.con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def meta_set(self, key: str, value) -> None:
        self.con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        self.con.execute("INSERT INTO meta(key, value) VALUES(?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        self.con.commit()

    # ---------- discount codes ----------
    def save_codes(self, codes: list[dict]) -> list[dict]:
        """Store the current codes; returns the ones we had never seen before."""
        now = int(time.time())
        new = []
        for c in codes:
            cur = self.con.execute(
                "UPDATE codes SET details=?, last_seen=? WHERE store=? AND code=?",
                (c["details"], now, c["store"], c["code"]))
            if cur.rowcount == 0:
                self.con.execute("INSERT INTO codes VALUES(?,?,?,?,?)",
                                 (c["store"], c["code"], c["details"], now, now))
                new.append(c)
        self.con.commit()
        return new

    def codes(self, max_age: int = 2 * 86400) -> list:
        """Current codes. noon's everyday 10% codes from coupon sites (other affiliates') give way to the
        owner's own noon code, which gives the same saving (links.NOON_COUPON)."""
        from .links import NOON_COUPON, NOON_COUPON_DETAILS, everyday_noon
        rows = self.con.execute(
            "SELECT * FROM codes WHERE last_seen>=? ORDER BY store, first_seen DESC",
            (int(time.time()) - max_age,)).fetchall()
        if not NOON_COUPON:
            return rows
        rows = [r for r in rows if not (r["store"] == "noon" and (r["code"] == NOON_COUPON or everyday_noon(r["details"])))]
        now = int(time.time())
        mine = {"store": "noon", "code": NOON_COUPON, "details": NOON_COUPON_DETAILS, "first_seen": now, "last_seen": now}
        at = next((i for i, r in enumerate(rows) if r["store"] >= "noon"), len(rows))
        return rows[:at] + [mine] + rows[at:]     # first of noon's codes, the list stays in store order

    def own_noon_codes(self) -> int:
        """Products already saved with another affiliate's everyday noon code get the owner's (same saving)."""
        from .links import own_coupon
        rows = self.con.execute("SELECT key, coupon FROM products WHERE store='noon' AND coupon LIKE '%الكود: %'").fetchall()
        changed = [(own_coupon("noon", r[1]), r[0]) for r in rows if own_coupon("noon", r[1]) != r[1]]
        if changed:
            self.con.executemany("UPDATE products SET coupon=? WHERE key=?", changed)
            self.con.commit()
        return len(changed)

    # ---------- users ----------
    # ---------- alerts held overnight ----------
    def hold(self, chat_id: int, key: str, price: float, reason: str) -> None:
        self.con.execute("INSERT INTO held(chat_id, key, price, reason, ts) VALUES(?,?,?,?,?)",
                         (chat_id, key, price, reason, int(time.time())))
        self.con.commit()

    def take_held(self) -> dict[int, list[sqlite3.Row]]:
        """Every held alert, by chat, with the product as it is now; the table is emptied."""
        rows = self.con.execute(
            """SELECT h.chat_id, h.price AS held_price, h.reason, h.ts AS held_at, p.* FROM held h
               JOIN products p ON p.key = h.key ORDER BY h.ts""").fetchall()
        self.con.execute("DELETE FROM held")
        self.con.commit()
        out: dict[int, list] = {}
        for r in rows:
            out.setdefault(r["chat_id"], []).append(r)
        return out

    def ensure_user(self, chat_id: int) -> sqlite3.Row:
        # the stores by name: a database made when there were three keeps those three as the column's default
        self.con.execute("INSERT OR IGNORE INTO users(chat_id, stores, joined) VALUES(?,?,?)",
                         (chat_id, ALL_STORES, int(time.time())))
        self.con.commit()
        return self.user(chat_id)

    def user(self, chat_id: int) -> sqlite3.Row:
        return self.con.execute("SELECT * FROM users WHERE chat_id=?", (chat_id,)).fetchone()

    def users(self) -> list[sqlite3.Row]:
        return self.con.execute("SELECT * FROM users WHERE paused=0").fetchall()

    def set_user(self, chat_id: int, **fields) -> None:
        for k, v in fields.items():
            assert k in {"stores", "min_drop", "paused", "scope", "night", "bank"}
            self.con.execute(f"UPDATE users SET {k}=?, changed=? WHERE chat_id=?", (v, int(time.time()), chat_id))
        self.con.commit()

    # ---------- watches ----------
    def add_watch(self, chat_id: int, key: str, target: float | None) -> None:
        self.con.execute(
            "INSERT INTO watches(chat_id, key, target, created) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id, key) DO UPDATE SET target=excluded.target, created=excluded.created",
            (chat_id, key, target, int(time.time())),
        )
        self.con.commit()

    def _tombstone(self, kind: str, chat_id: int, ref: str) -> None:
        self.con.execute("INSERT OR IGNORE INTO tombstones VALUES(?,?,?,?)", (kind, chat_id, ref, int(time.time())))

    def remove_watch(self, chat_id: int, key: str) -> bool:
        self._tombstone("watch", chat_id, key)
        cur = self.con.execute("DELETE FROM watches WHERE chat_id=? AND key=?", (chat_id, key))
        self.con.commit()
        return cur.rowcount > 0

    OUT_OF_STOCK_AGE = 3 * DAY_S

    def model_market(self, model_key: str, max_age: float = 2 * DAY_S) -> dict | None:
        """{'stores', 'low', 'high'} of a phone model's current offers, or None."""
        r = self.con.execute("SELECT COUNT(DISTINCT store), MIN(last_price), MAX(last_price) FROM products "
                             "WHERE model_key=? AND oos_at IS NULL AND last_seen>?",
                             (model_key, time.time() - max_age)).fetchone()
        return {"stores": r[0], "low": r[1], "high": r[2]} if r and r[0] else None

    def stale_best_offers(self, older_than: float = 6 * 3600, window: float = 2 * DAY_S,
                          now: float | None = None) -> list:
        """Phone offers that are the cheapest of their model (what the app and /price show first) but that the
        crawl hasn't seen for a while: a store's listing pages reach only its most popular phones, so these
        can be a day old and wrong. Oldest first."""
        now = now or time.time()
        rows = self.con.execute(
            "SELECT key, store, sku, url, title, brand, category, model_key, last_price, last_seen FROM products "
            "WHERE category='mobiles' AND model_key IS NOT NULL AND oos_at IS NULL AND last_seen > ?",
            (now - window,)).fetchall()
        best: dict = {}
        for r in rows:
            b = best.get(r["model_key"])
            if b is None or r["last_price"] < b["last_price"]:
                best[r["model_key"]] = r
        return sorted((r for r in best.values() if now - r["last_seen"] > older_than), key=lambda r: r["last_seen"])

    def mark_out_of_stock(self, p: Product, now: int | None = None) -> None:
        """The store lists it as out of stock: not a current offer anywhere (deals, prices, search, the app) until
        it's back. Its last price stays as history; no new price point."""
        self.stock_version = getattr(self, "stock_version", 0) + 1     # remembered /top lists are stale now
        now = now or int(time.time())
        if self.product(p.key) is None:
            self.record_sold_out(p)
        self.con.execute("UPDATE products SET oos_at=?, last_seen=MIN(last_seen, ?) WHERE key=?",
                         (now, now - self.OUT_OF_STOCK_AGE, p.key))
        self.con.commit()

    def record_sold_out(self, p: Product) -> None:
        """A product you can't buy now: keep its name and link (for a watch) but add no price,
        so it never shows as a current offer."""
        self.stock_version = getattr(self, "stock_version", 0) + 1
        if self.product(p.key) is not None:
            return
        now = int(time.time())
        self.record(p, now)
        self.con.execute("DELETE FROM prices WHERE key=? AND ts=?", (p.key, now))
        self.con.execute("UPDATE products SET last_seen=0, first_seen=? WHERE key=?", (now, p.key))
        self.con.commit()

    def watches(self, chat_id: int | None = None) -> list[sqlite3.Row]:
        q = """SELECT w.*, p.title, p.url, p.last_price, p.store FROM watches w
               JOIN products p ON p.key = w.key"""
        if chat_id is None:
            return self.con.execute(q).fetchall()
        return self.con.execute(q + " WHERE w.chat_id=?", (chat_id,)).fetchall()

    # ---------- whole-phone watches (from the Mini App) ----------
    @staticmethod
    def model_id(model_key: str) -> str:
        """A short id for a model key that fits a Telegram start link."""
        import hashlib
        return hashlib.sha1(model_key.encode("utf-8")).hexdigest()[:12]

    def model_by_id(self, mid: str, now: int | None = None) -> str | None:
        now = now or int(time.time())
        for (mk,) in self.con.execute("SELECT DISTINCT model_key FROM products WHERE category='mobiles' "
                                      "AND model_key IS NOT NULL AND last_seen>=?", (now - 2 * DAY_S,)):
            if self.model_id(mk) == mid:
                return mk
        for (mk,) in self.con.execute("SELECT model FROM model_watches"):
            if self.model_id(mk) == mid:
                return mk
        return None

    def model_low(self, model_key: str, now: int | None = None) -> sqlite3.Row | None:
        """The phone's cheapest current offer in any store (tax-paid first); none while every store is sold out."""
        now = now or int(time.time())
        return self.con.execute(
            "SELECT * FROM products WHERE model_key=? AND last_seen>=? AND last_price>0 AND oos_at IS NULL "
            "ORDER BY COALESCE(tax,'')='unpaid', last_price LIMIT 1", (model_key, now - 2 * DAY_S)).fetchone()

    def add_model_watch(self, chat_id: int, model_key: str, title: str, best: float) -> None:
        self.con.execute(
            "INSERT INTO model_watches(chat_id, model, title, best, created) VALUES(?,?,?,?,?) "
            "ON CONFLICT(chat_id, model) DO UPDATE SET best=excluded.best, title=excluded.title, created=excluded.created",
            (chat_id, model_key, title, best, int(time.time())))
        self.con.commit()

    def remove_model_watch(self, chat_id: int, model_key: str) -> bool:
        self._tombstone("model", chat_id, model_key)
        cur = self.con.execute("DELETE FROM model_watches WHERE chat_id=? AND model=?", (chat_id, model_key))
        self.con.commit()
        return cur.rowcount > 0

    def model_watches(self, chat_id: int | None = None) -> list[sqlite3.Row]:
        if chat_id is None:
            return self.con.execute("SELECT * FROM model_watches").fetchall()
        return self.con.execute("SELECT * FROM model_watches WHERE chat_id=? ORDER BY created", (chat_id,)).fetchall()

    def set_model_best(self, chat_id: int, model_key: str, best: float) -> None:
        self.con.execute("UPDATE model_watches SET best=? WHERE chat_id=? AND model=?", (best, chat_id, model_key))
        self.con.commit()

    # ---------- keywords ----------
    def add_keyword(self, chat_id: int, kw: str, target: float | None = None, best: float | None = None) -> None:
        self.con.execute(
            "INSERT INTO keywords(chat_id, keyword, created, target, best) VALUES(?,?,?,?,?) "
            "ON CONFLICT(chat_id, keyword) DO UPDATE SET target=excluded.target, best=excluded.best, "
            "created=excluded.created",
            (chat_id, kw, int(time.time()), target, best),
        )
        self.con.commit()

    def set_keyword_best(self, rowid: int, best: float) -> None:
        self.con.execute("UPDATE keywords SET best=? WHERE rowid=?", (best, rowid))
        self.con.commit()

    def remove_keyword(self, chat_id: int, kw: str) -> bool:
        self._tombstone("keyword", chat_id, kw)
        cur = self.con.execute("DELETE FROM keywords WHERE chat_id=? AND keyword=?", (chat_id, kw))
        self.con.commit()
        return cur.rowcount > 0

    def remove_keyword_id(self, chat_id: int, rowid: int) -> bool:
        row = self.con.execute("SELECT keyword FROM keywords WHERE chat_id=? AND rowid=?", (chat_id, rowid)).fetchone()
        if row:
            self._tombstone("keyword", chat_id, row["keyword"])
        cur = self.con.execute("DELETE FROM keywords WHERE chat_id=? AND rowid=?", (chat_id, rowid))
        self.con.commit()
        return cur.rowcount > 0

    def keywords(self, chat_id: int | None = None) -> list[sqlite3.Row]:
        if chat_id is None:
            return self.con.execute("SELECT rowid AS id, * FROM keywords").fetchall()
        return self.con.execute(
            "SELECT rowid AS id, * FROM keywords WHERE chat_id=?", (chat_id,)
        ).fetchall()

    # ---------- alert de-duplication ----------
    def should_alert(self, chat_id: int, key: str, price: float, cooldown: int = 3 * 86400) -> bool:
        """Alert again only if the price is lower than the last alert, or the cooldown passed."""
        last = self.con.execute(
            "SELECT price, ts FROM alerts WHERE chat_id=? AND key=? ORDER BY ts DESC LIMIT 1",
            (chat_id, key),
        ).fetchone()
        if last is None:
            return True
        if price < last["price"] * 0.98:
            return True
        return time.time() - last["ts"] > cooldown and price < last["price"]

    def others_sent(self, chat_id, seconds: int = 86400) -> int:
        """How many alerts about anything but phones this chat got lately."""
        return self.con.execute(
            "SELECT COUNT(*) FROM alerts a JOIN products p ON p.key=a.key WHERE a.chat_id=? AND a.ts>=? "
            "AND p.category<>'mobiles'", (chat_id, int(time.time()) - seconds)).fetchone()[0]

    def sent_count(self, chat_id, seconds: int = 86400) -> int:
        """How many alerts of any kind this chat got lately."""
        return self.con.execute("SELECT COUNT(*) FROM alerts WHERE chat_id=? AND ts>=?", (chat_id, int(time.time()) - seconds)).fetchone()[0]

    def family_low(self, model_key: str, store: str, max_age: int = 2 * 86400) -> float | None:
        """The cheapest price of the same phone in any storage size at the other stores."""
        name = "|".join(model_key.split("|")[:2]) + "|"
        return self.con.execute(
            "SELECT MIN(last_price) FROM products WHERE model_key>=? AND model_key<? AND store<>? AND last_seen>=? "
            "AND oos_at IS NULL AND COALESCE(tax,'')<>'unpaid'",
            (name, name + "\uffff", store, int(time.time()) - max_age)).fetchone()[0]

    def told_of_model(self, chat_id, key: str, price: float, seconds: int = 3 * 86400) -> bool:
        """Did this chat hear lately of the same model (another colour or store) at this price or less?"""
        row = self.con.execute("SELECT model_key FROM products WHERE key=?", (key,)).fetchone()
        if row is None or not row["model_key"] or row["model_key"].endswith("|0"):
            return False
        return self.con.execute(
            "SELECT 1 FROM alerts a JOIN products p ON p.key=a.key WHERE a.chat_id=? AND a.ts>=? AND p.model_key=? "
            "AND a.key<>? AND a.price<=? LIMIT 1",
            (chat_id, int(time.time()) - seconds, row["model_key"], key, price * 1.005)).fetchone() is not None

    def sent_within(self, chat_id, key: str, seconds: int) -> bool:
        row = self.con.execute(
            "SELECT 1 FROM alerts WHERE chat_id=? AND key=? AND ts>=? LIMIT 1",
            (chat_id, key, int(time.time()) - seconds),
        ).fetchone()
        return row is not None

    def mark_alert(self, chat_id: int, key: str, price: float) -> None:
        self.con.execute(
            "INSERT INTO alerts(chat_id, key, price, ts) VALUES(?,?,?,?)",
            (chat_id, key, price, int(time.time())),
        )
        self.con.commit()


STEP = 2000     # rows written before the others get their turn: the bot also writes to this file while it answers


def delete_rows(con, table: str, ids: list[int]) -> int:
    for i in range(0, len(ids), STEP):
        part = ids[i:i + STEP]
        con.execute(f"DELETE FROM {table} WHERE rowid IN ({','.join('?' * len(part))})", part)
        con.commit()
    return len(ids)


def delete_in_steps(con, table: str, where: str, params=()) -> int:
    """DELETE ... WHERE, found first (reading keeps nobody waiting) and then deleted a few thousand at a time."""
    return delete_rows(con, table, [r[0] for r in con.execute(f"SELECT rowid FROM {table} WHERE {where}", params)])


def compact_history(con, keep_recent: int = 3 * 86400) -> int:
    """Drop the points inside a stretch of the same price (older than `keep_recent`): its first and last point
    say it all. Keeps the database small; the newest days stay whole for the deal checks."""
    return delete_rows(con, "prices", [r[0] for r in con.execute(
        """SELECT rid FROM (SELECT rowid AS rid, price, ts, LAG(price) OVER w AS prev, LEAD(price) OVER w AS nxt
                            FROM prices WINDOW w AS (PARTITION BY key ORDER BY ts))
           WHERE price=prev AND price=nxt AND ts<?""", (int(time.time()) - keep_recent,))])
