"""SQLite storage: products, price history, users, watches, keywords, sent alerts."""
from __future__ import annotations

import json
import sqlite3
import time

from .stores import Product

ALL_STORES = "amazon,jumia,noon"

SCHEMA = f"""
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
CREATE TABLE IF NOT EXISTS codes (
    store TEXT, code TEXT, details TEXT, first_seen INTEGER, last_seen INTEGER,
    PRIMARY KEY(store, code)
);
"""

# store a new history point only if the price moved or the last point is this old
HISTORY_HEARTBEAT = 6 * 3600


class DB:
    def __init__(self, path: str):
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        cols = {r["name"] for r in self.con.execute("PRAGMA table_info(products)")}
        for col, typ in (("brand", "TEXT"), ("category", "TEXT"), ("coupon", "TEXT"), ("coupon_price", "REAL"),
                         ("model_key", "TEXT"), ("tax", "TEXT"), ("peers", "TEXT")):
            if col not in cols:   # upgrade older databases
                self.con.execute(f"ALTER TABLE products ADD COLUMN {col} {typ}")
        self.con.execute("CREATE INDEX IF NOT EXISTS idx_products_model ON products(model_key)")
        self.con.commit()

    # ---------- products & prices ----------
    def record(self, p: Product, now: int | None = None) -> None:
        from .verify import model_key, tax_status
        now = now or int(time.time())
        mkey = model_key(p.brand, p.title) if p.category == "mobiles" else None
        tax = tax_status(f"{p.title} {p.seller or ''}")
        self.con.execute(
            """INSERT INTO products(key, store, sku, title, url, image, last_price, last_list_price,
                                   first_seen, last_seen, brand, category, coupon, coupon_price, model_key, tax, peers)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(key) DO UPDATE SET title=excluded.title, url=excluded.url,
                 image=COALESCE(excluded.image, products.image), last_price=excluded.last_price,
                 last_list_price=excluded.last_list_price, last_seen=excluded.last_seen,
                 brand=COALESCE(excluded.brand, products.brand),
                 category=COALESCE(excluded.category, products.category), coupon=excluded.coupon,
                 coupon_price=excluded.coupon_price, model_key=excluded.model_key,
                 tax=COALESCE(excluded.tax, products.tax), peers=excluded.peers""",
            (p.key, p.store, p.sku, p.title, p.url, p.image, p.price, p.list_price, now, now,
             (p.brand or "").lower() or None, p.category, p.coupon, p.coupon_price, mkey, tax,
             json.dumps(p.peers, ensure_ascii=False) if p.peers else None),
        )
        last = self.con.execute(
            "SELECT price, ts FROM prices WHERE key=? ORDER BY ts DESC LIMIT 1", (p.key,)
        ).fetchone()
        if last is None or last["price"] != p.price or now - last["ts"] >= HISTORY_HEARTBEAT:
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
                "points": one("SELECT COUNT(*) FROM prices"),
                "users": one("SELECT COUNT(*) FROM users")}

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

    def codes(self, max_age: int = 2 * 86400) -> list[sqlite3.Row]:
        return self.con.execute(
            "SELECT * FROM codes WHERE last_seen>=? ORDER BY store, first_seen DESC",
            (int(time.time()) - max_age,)).fetchall()

    # ---------- users ----------
    def ensure_user(self, chat_id: int) -> sqlite3.Row:
        self.con.execute(
            "INSERT OR IGNORE INTO users(chat_id, joined) VALUES(?,?)", (chat_id, int(time.time()))
        )
        self.con.commit()
        return self.user(chat_id)

    def user(self, chat_id: int) -> sqlite3.Row:
        return self.con.execute("SELECT * FROM users WHERE chat_id=?", (chat_id,)).fetchone()

    def users(self) -> list[sqlite3.Row]:
        return self.con.execute("SELECT * FROM users WHERE paused=0").fetchall()

    def set_user(self, chat_id: int, **fields) -> None:
        for k, v in fields.items():
            assert k in {"stores", "min_drop", "paused"}
            self.con.execute(f"UPDATE users SET {k}=? WHERE chat_id=?", (v, chat_id))
        self.con.commit()

    # ---------- watches ----------
    def add_watch(self, chat_id: int, key: str, target: float | None) -> None:
        self.con.execute(
            "INSERT INTO watches(chat_id, key, target, created) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id, key) DO UPDATE SET target=excluded.target",
            (chat_id, key, target, int(time.time())),
        )
        self.con.commit()

    def remove_watch(self, chat_id: int, key: str) -> bool:
        cur = self.con.execute("DELETE FROM watches WHERE chat_id=? AND key=?", (chat_id, key))
        self.con.commit()
        return cur.rowcount > 0

    def watches(self, chat_id: int | None = None) -> list[sqlite3.Row]:
        q = """SELECT w.*, p.title, p.url, p.last_price, p.store FROM watches w
               JOIN products p ON p.key = w.key"""
        if chat_id is None:
            return self.con.execute(q).fetchall()
        return self.con.execute(q + " WHERE w.chat_id=?", (chat_id,)).fetchall()

    # ---------- keywords ----------
    def add_keyword(self, chat_id: int, kw: str) -> None:
        self.con.execute(
            "INSERT OR IGNORE INTO keywords(chat_id, keyword, created) VALUES(?,?,?)",
            (chat_id, kw, int(time.time())),
        )
        self.con.commit()

    def remove_keyword(self, chat_id: int, kw: str) -> bool:
        cur = self.con.execute("DELETE FROM keywords WHERE chat_id=? AND keyword=?", (chat_id, kw))
        self.con.commit()
        return cur.rowcount > 0

    def remove_keyword_id(self, chat_id: int, rowid: int) -> bool:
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
