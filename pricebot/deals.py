"""Deal detection from our own price history.

The store's "was" price is often inflated, so a deal is judged against what we
actually saw: the 30-day average, the previous price and the all-time low.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .db import DB
from .stores import Product

DAY = 86400
MIN_POINTS = 3            # need at least this many observations...
MIN_SPAN = 1 * DAY        # ...spread over at least this long, before calling a deal
NOT_A_PRICE = 2.5         # an earlier reading over this many times today's price was never a price: Jumia sellers list
                          # tea at 10,000 and cookers at 150,000 until they type the real one ("نزل 92%")


@dataclass
class DealInfo:
    price: float
    avg30: float | None
    min30: float | None
    max30: float | None
    prev: float | None
    all_time_low: float | None
    points: int
    drop_vs_avg: float = 0.0       # % below the 30-day average
    drop_vs_prev: float = 0.0      # % below the previous observed price
    is_all_time_low: bool = False
    claimed_discount: float = 0.0  # % the store claims (list price vs price)
    fake_discount: bool = False    # store's "was" price is above anything we ever saw
    drop_with_coupon: float = 0.0  # % below the 30-day average after applying the coupon
    others: list = None            # [(store, price, url)] same phone on the other stores
    vs_others: float | None = None # % cheaper than the cheapest other store (negative = pricier)
    others_from_listing: bool = False  # comparison taken from a comparison site's grouping, not our own match
    tax: str | None = None         # 'paid' / 'unpaid' if the listing says so
    fell: float = 0.0              # % below the lowest price it had in the last 30 days, before today's
    fell_from: float | None = None # that price...
    fell_from_ts: int | None = None  # ...the last time we saw it...
    fell_at: int | None = None     # ...and since when it has today's price

    @property
    def claim_verified(self) -> bool | None:
        """Is the store's own discount backed by the other stores' prices? None = can't tell."""
        if self.vs_others is None:
            return None
        return self.vs_others >= 5

    @property
    def cheapest_other(self):
        return min(self.others, key=lambda o: o[1]) if self.others else None

    @property
    def has_history(self) -> bool:
        return self.points >= MIN_POINTS

    @property
    def best_drop(self) -> float:
        return max(self.drop_vs_avg, self.drop_vs_prev, self.drop_with_coupon)

    def is_deal(self, min_drop: float) -> bool:
        return self.has_history and self.best_drop >= min_drop

    @property
    def fire(self) -> str:
        d = self.best_drop
        return "🔥🔥🔥" if d >= 40 else "🔥🔥" if d >= 25 else "🔥"


def pct(old: float | None, new: float) -> float:
    if not old or old <= 0:
        return 0.0
    return round((old - new) / old * 100, 1)


def real_fall(rows, price: float, now: int) -> tuple[float, float, int, int] | None:
    """(percent, the price before, when it was last seen, since when it's today's price), or None. Before means the LOWEST
    price of the 30 days before: a TV that went 24,999, 29,999, 23,499 is 6% off, not 22%, and a price that was raised
    and brought back is no fall at all. rows: oldest first."""
    at, i = now, len(rows)
    while i and (abs(rows[i - 1]["price"] - price) <= price * 0.005         # the last steps of one fall are that fall
                 or price < rows[i - 1]["price"] <= price * 1.03 and rows[i - 1]["ts"] >= now - 2 * DAY):
        i -= 1
        at = rows[i]["ts"]
    before = [r for r in rows[:i] if r["ts"] >= now - 30 * DAY]
    low = min((r["price"] for r in before), default=0)
    if low <= price * 1.005:
        return None
    return pct(low, price), low, max(r["ts"] for r in before if r["price"] <= low * 1.005), at


_STORE_NAMES = {"amazon": "amazon", "amazon eg": "amazon", "amazon.eg": "amazon", "amazon egypt": "amazon",
                "noon": "noon", "noon egypt": "noon", "jumia": "jumia", "jumia egypt": "jumia", "b.tech": "btech",
                "btech": "btech", "b tech": "btech", "dream 2000": "dream2000", "dream2000": "dream2000",
                "vodafone": "vodafone", "vodafone egypt": "vodafone", "vodafone eshop": "vodafone",
                "alsheikh": "alsheikh", "al sheikh": "alsheikh", "alsheikh stores": "alsheikh",
                "mobilaty": "mobilaty", "2b": "twob", "2b egypt": "twob", "orange": "orange", "اورنج": "orange", "أورنج": "orange",
                "raya": "raya", "raya shop": "raya", "rayashop": "raya", "راية": "raya", "tradeline": "tradeline",
                "trade line": "tradeline", "kimo": "kimo", "kimo store": "kimo",
                "xprs": "xprs", "اكسبرس": "xprs"}


def store_id(name: str) -> str:
    """'Amazon EG' (as comparison sites write it) -> 'amazon', so it shows with our own store names."""
    return _STORE_NAMES.get((name or "").strip().lower(), name)


def analyze(db: DB, p: Product, now: int | None = None) -> DealInfo:
    """Call after db.record(p): the current price is the newest history point."""
    now = now or int(time.time())
    all_rows = [r for r in db.history(p.key, 0) if r["price"] <= p.price * NOT_A_PRICE]
    rows30 = [r for r in all_rows if r["ts"] >= now - 30 * DAY]
    # history *before* the current observation
    past = all_rows[:-1] if all_rows and all_rows[-1]["price"] == p.price else all_rows
    past30 = [r for r in past if r["ts"] >= now - 30 * DAY]
    span = (past[-1]["ts"] - past[0]["ts"]) if len(past) >= 2 else 0

    prices30 = [r["price"] for r in past30]
    avg30 = sum(prices30) / len(prices30) if prices30 else None
    info = DealInfo(
        price=p.price,
        avg30=round(avg30, 2) if avg30 else None,
        min30=min(prices30) if prices30 else None,
        max30=max(prices30) if prices30 else None,
        prev=past[-1]["price"] if past else None,
        all_time_low=min((r["price"] for r in past), default=None),
        points=len(past) if span >= MIN_SPAN else min(len(past), MIN_POINTS - 1),
    )
    info.drop_vs_avg = max(0.0, pct(info.avg30, p.price))
    info.drop_vs_prev = max(0.0, pct(info.prev, p.price))
    day_ago = next((r["price"] for r in reversed(past) if r["ts"] <= now - DAY), None)
    if day_ago:                    # 2,000 for a week, 4,999 since the morning, 1,699 now: 15% off, not 66%
        info.drop_vs_prev = min(info.drop_vs_prev, max(0.0, pct(day_ago, p.price)))
    if len(past) >= 2 and p.price >= past[-2]["price"] * 0.98:
        info.drop_vs_prev = 0.0    # back where it was before one high reading: a blip, not a drop
    recent = [r["price"] for r in past if r["ts"] >= now - 3 * DAY]
    if recent and p.price > min(recent) * 1.005:
        # it fell earlier and is going back up now, or its sellers take turns (6,970, 34,970, 9,970...): not today's deal
        info.drop_vs_avg = info.drop_vs_prev = 0.0
    if prices30:
        mid = sorted(prices30)[len(prices30) // 2]
        info.drop_vs_avg = min(info.drop_vs_avg, max(0.0, pct(mid, p.price)))   # one odd high reading can't make a drop
    fall = real_fall(all_rows, p.price, now)
    if fall:
        info.fell, info.fell_from, info.fell_from_ts, info.fell_at = fall
    info.drop_vs_avg, info.drop_vs_prev = min(info.drop_vs_avg, info.fell), min(info.drop_vs_prev, info.fell)
    info.is_all_time_low = info.all_time_low is not None and p.best_price < info.all_time_low
    if p.coupon_price and p.coupon_price < p.price:
        info.drop_with_coupon = max(0.0, pct(min(info.fell_from or p.price, info.avg30 or p.price), p.coupon_price))
    from .verify import other_stores, product_key, tax_status
    row = db.product(p.key)
    key = row["model_key"] if row is not None else product_key(p.brand, p.title, p.category)
    from .verify import ram_gb
    info.others = other_stores(db, p.store, key, ram=ram_gb(p.title))
    if not info.others and row is not None and row["peers"]:
        # the source itself lists other shops for this exact phone (Pricena for noon)
        import json
        info.others = [(store_id(name), price, "") for name, price in json.loads(row["peers"])]
        info.others_from_listing = bool(info.others)
    if info.others:
        info.vs_others = pct(min(o[1] for o in info.others), p.best_price)
        if abs(info.vs_others) > 45:
            # real price gaps for the same phone are never this big: it's a different variant
            info.others, info.vs_others = [], None
    info.tax = (row["tax"] if row is not None and "tax" in row.keys() else None) or tax_status(p.title)
    if p.list_price and p.list_price > p.price:
        info.claimed_discount = pct(p.list_price, p.price)
        seen_max = max((r["price"] for r in rows30), default=None)
        info.fake_discount = (
            info.has_history and seen_max is not None and p.list_price > seen_max * 1.05
        )
    return info
