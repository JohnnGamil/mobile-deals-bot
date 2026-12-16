"""The phone market as a whole: did prices go up or down, by brand, and which models moved most.

The index follows each listing the bot saw at the start of a window and is still on sale now (same
store, same product), so a new cheap phone arriving doesn't look like the market getting cheaper.
Change = the median of those listings' own changes; a listing whose price more than halved or
doubled is a mistake or a different product and is left out.
"""
from __future__ import annotations

import io
import statistics
import time
from bisect import bisect_right

WINDOWS = ((1, "آخر 24 ساعة"), (7, "آخر أسبوع"), (30, "آخر شهر"), (90, "آخر 3 شهور"))
MIN_LISTINGS = 30


def _history(db, category: str, since: int) -> tuple[dict[str, list[tuple[int, float]]], dict[str, object]]:
    """{key: [(ts, price), ...] sorted} for listings still on sale, and their product rows."""
    now = int(time.time())
    rows = {r["key"]: r for r in db.con.execute(
        "SELECT * FROM products WHERE category=? AND last_seen>=?", (category, now - 2 * 86400))}
    hist: dict[str, list[tuple[int, float]]] = {}
    for key, price, ts in db.con.execute(
            "SELECT p.key, p.price, p.ts FROM prices p JOIN products r ON r.key=p.key "
            "WHERE r.category=? AND r.last_seen>=? AND p.ts>=? ORDER BY p.ts", (category, now - 2 * 86400, since)):
        hist.setdefault(key, []).append((ts, price))
    return hist, rows


def _price_at(points: list[tuple[int, float]], ts: int) -> float | None:
    i = bisect_right([t for t, _ in points], ts)
    return points[i - 1][1] if i else None


def index(db, category: str = "mobiles", now: int | None = None) -> dict:
    """{'windows': [(label, days, change %, n, up, down)], 'brands': [(brand, change %, n)],
        'movers': [(row, old, new)], 'series': [(ts, index value)], 'since': first ts}."""
    from .catalog import normalize_brand
    now = now or int(time.time())
    hist, rows = _history(db, category, now - 91 * 86400)
    if not hist:
        return {"windows": [], "brands": [], "movers": [], "series": [], "since": None}
    first = min(p[0][0] for p in hist.values())
    out = {"windows": [], "brands": [], "movers": [], "series": [], "since": first}
    best_changes = None
    for days, label in WINDOWS:
        start = now - days * 86400
        if start < first:
            break
        changes = {}
        for key, points in hist.items():
            old = _price_at(points, start)
            new = rows[key]["last_price"] if key in rows else None
            if old and new and 0.5 <= new / old <= 2:
                changes[key] = (old, new)
        if len(changes) < MIN_LISTINGS:
            break
        ratios = [n / o for o, n in changes.values()]
        out["windows"].append((label, days, (statistics.median(ratios) - 1) * 100,
                               (statistics.fmean(ratios) - 1) * 100, len(ratios),
                               sum(r > 1.005 for r in ratios), sum(r < 0.995 for r in ratios)))
        best_changes = changes
    if best_changes:                       # the longest window: by brand and the biggest movers
        by_brand: dict[str, list[float]] = {}
        for key, (o, n) in best_changes.items():
            r = rows[key]
            b = normalize_brand(r["brand"], r["title"]) or ""
            if b:
                by_brand.setdefault(b, []).append(n / o)
        out["brands"] = sorted(((b, (statistics.fmean([min(max(x, 0.75), 1.33) for x in v]) - 1) * 100, len(v))
                                for b, v in by_brand.items()
                                if len(v) >= 8), key=lambda x: x[1])
        moved = [(rows[k], o, n) for k, (o, n) in best_changes.items()
                 if 0.03 <= abs(n / o - 1) and 0.75 <= n / o <= 1.33]   # a bigger jump is usually a listing mix-up
        moved.sort(key=lambda x: x[2] / x[1])
        seen, movers = set(), []
        for m in moved:                   # one line per model, not per colour
            mk = m[0]["model_key"] or m[0]["key"]
            if mk not in seen:
                seen.add(mk)
                movers.append(m)
        out["movers"] = movers
    # the index over time: average price of the listings seen at the start, start = 100
    step = 3 * 3600 if now - first < 4 * 86400 else 86400
    base = {k: p[0][1] for k, p in hist.items() if p[0][0] <= first + step and k in rows}
    if len(base) >= MIN_LISTINGS:
        t = first + step
        while t <= now:
            vals = [(_price_at(hist[k], t) or b) / b for k, b in base.items()]
            vals = [v for v in vals if 0.5 <= v <= 2]
            out["series"].append((t, statistics.fmean(vals) * 100))
            t += step
        out["series"].append((now, out["series"][-1][1] if out["series"] else 100))
    return out


def index_chart(series: list[tuple[int, float]]) -> bytes | None:
    """The index line (start = 100). English labels: matplotlib can't join Arabic letters."""
    if len(series) < 3:
        return None
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    from datetime import datetime
    from .chart import CAIRO
    fig, ax = plt.subplots(figsize=(8, 4), dpi=130)
    try:
        xs = [datetime.fromtimestamp(t, CAIRO) for t, _ in series]
        ys = [v for _, v in series]
        color = "#dc2626" if ys[-1] > 100 else "#16a34a"
        ax.plot(xs, ys, linewidth=2.4, color=color)
        ax.axhline(100, color="#9ca3af", linewidth=1, linestyle="--")
        ax.fill_between(xs, ys, 100, color=color, alpha=0.12)
        ax.annotate(f"{ys[-1]:.1f}", (xs[-1], ys[-1]), textcoords="offset points", xytext=(4, 4), color=color)
        locator = mdates.AutoDateLocator(tz=CAIRO, minticks=3, maxticks=8)
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator, tz=CAIRO))
        lo, hi = min(ys + [100]), max(ys + [100])
        pad = max((hi - lo) * 0.2, 0.3)
        ax.set_ylim(lo - pad, hi + pad)
        ax.set_title("Egypt phone price index (start = 100)", fontsize=11)
        ax.grid(True, alpha=0.25)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        return buf.getvalue()
    finally:
        plt.close(fig)


def fake_discounts(db, min_claim: float = 20, max_age: int = 12 * 3600, now: int | None = None) -> list[dict]:
    """Phones whose store shows a big "was" price, while other stores sell the very same model (same storage)
    for the same money or less: the discount isn't real. One per model, the biggest claim first.
    -> [{'row', 'claimed': %, 'was', 'other_store', 'other_price', 'n_others'}]"""
    import re
    now = now or int(time.time())
    rows = [r for r in db.con.execute(
        "SELECT * FROM products WHERE category='mobiles' AND last_seen>=? AND model_key IS NOT NULL",
        (now - max_age,)) if not re.search(r"\|0(\||$)", r["model_key"])]
    by_model: dict[str, dict[str, object]] = {}
    for r in rows:                               # each store's cheapest tax-paid offer for each model
        if (r["tax"] or "") == "unpaid":
            continue                             # a phone without the tax isn't the same deal
        cur = by_model.setdefault(r["model_key"], {}).get(r["store"])
        if cur is None or r["last_price"] < cur["last_price"]:
            by_model[r["model_key"]][r["store"]] = r
    out, seen = [], set()
    for r in rows:
        was, price = r["last_list_price"], r["last_price"]
        if not was or was <= price:
            continue
        claimed = (was - price) / was * 100
        if claimed < min_claim:
            continue
        others = [o for s, o in by_model.get(r["model_key"], {}).items() if s != r["store"]]
        if not others:
            continue
        best = min(others, key=lambda o: o["last_price"])
        # the same or cheaper elsewhere, and close enough to be the same phone (not a part or a mix-up)
        if not (price * 0.55 <= best["last_price"] <= price):
            continue
        if r["model_key"] in seen:
            continue
        seen.add(r["model_key"])
        out.append({"row": r, "claimed": claimed, "was": was, "other_store": best["store"],
                    "other_price": best["last_price"], "other_url": best["url"], "n_others": len(others)})
    out.sort(key=lambda x: -x["claimed"])
    return out


def fake_by_store(db, min_claim: float = 20, now: int | None = None) -> list[tuple[str, int, int]]:
    """(store, fake discounts, discounts we could check) — the share of a store's big discounts that other stores
    beat. A discount we could check = a big "was" price on a phone some other store also sells."""
    now = now or int(time.time())
    fakes = fake_discounts(db, min_claim, now=now)
    fake_keys = {}
    for f in fakes:
        fake_keys.setdefault(f["row"]["store"], set()).add(f["row"]["model_key"])
    checked: dict[str, set] = {}
    models_by_store: dict[str, set] = {}
    rows = list(db.con.execute(
        "SELECT store, model_key, last_price, last_list_price, tax FROM products WHERE category='mobiles' "
        "AND last_seen>=? AND model_key IS NOT NULL", (now - 12 * 3600,)))
    for r in rows:
        if (r["tax"] or "") != "unpaid":
            models_by_store.setdefault(r["model_key"], set()).add(r["store"])
    for r in rows:
        was, price = r["last_list_price"], r["last_price"]
        if was and was > price and (was - price) / was * 100 >= min_claim \
                and len(models_by_store.get(r["model_key"], set()) - {r["store"]}) > 0:
            checked.setdefault(r["store"], set()).add(r["model_key"])
    out = [(s, len(fake_keys.get(s, ())), len(v)) for s, v in checked.items() if len(v) >= 5]
    return sorted(out, key=lambda x: -x[1] / x[2])


def store_ranking(db, max_age: int = 12 * 3600, now: int | None = None) -> dict:
    """Which store is cheapest for the phones several stores sell (same model and storage, tax-paid).
    -> {'models': n compared, 'stores': [(store, wins, ties, carried, avg % above the cheapest)]}"""
    import re
    now = now or int(time.time())
    best: dict[str, dict[str, float]] = {}
    for r in db.con.execute("SELECT store, model_key, last_price, tax FROM products WHERE category='mobiles' "
                            "AND last_seen>=? AND model_key IS NOT NULL", (now - max_age,)):
        if re.search(r"\|0(\||$)", r["model_key"]) or (r["tax"] or "") == "unpaid":
            continue
        cur = best.setdefault(r["model_key"], {})
        cur[r["store"]] = min(cur.get(r["store"], float("inf")), r["last_price"])
    stats: dict[str, list] = {}
    models = 0
    for mk, prices in best.items():
        if len(prices) < 2:
            continue
        low = min(prices.values())
        if max(prices.values()) > low * 1.8:
            continue                              # that gap means two different phones under one key
        models += 1
        winners = [s for s, p in prices.items() if p <= low * 1.001]
        for s, p in prices.items():
            st = stats.setdefault(s, [0, 0, 0, 0.0])
            st[2] += 1
            st[3] += (p / low - 1) * 100
            if s in winners:
                st[0 if len(winners) == 1 else 1] += 1
    rows = [(s, w, t, n, gap / n) for s, (w, t, n, gap) in stats.items() if n >= 10]
    rows.sort(key=lambda x: ((x[1] + x[2]) / x[3], -x[4]), reverse=True)
    return {"models": models, "stores": rows}
