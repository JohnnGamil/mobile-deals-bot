"""A snapshot of the phone market for the Telegram Mini App (webapp/): plain JSON, no user data.

One entry per phone model (brand + model + storage): each store's cheapest current offer with its link,
0% installment plan and whether its "was" price is a fake discount, plus the model's daily lowest price over
the last 30 days. Then the market index, the store ranking and the fake discounts. Only prices the stores
publish themselves; nothing about who uses the bot.
"""
from __future__ import annotations

import json
import os
import re
import time

HISTORY_DAYS = 30


def build(db, now: int | None = None) -> dict:
    from . import installments, market
    from .stores import STORE_LABELS
    now = now or int(time.time())
    rows = [r for r in db.con.execute(
        "SELECT * FROM products WHERE category='mobiles' AND last_seen>=? AND model_key IS NOT NULL",
        (now - 2 * 86400,)) if not re.search(r"\|0(\||$)", r["model_key"])]
    models: dict[str, dict] = {}
    key_model: dict[str, str] = {}
    for r in rows:
        mk = r["model_key"]
        m = models.setdefault(mk, {"k": mk, "t": r["title"], "b": (r["brand"] or "").title(), "o": {}})
        key_model[r["key"]] = mk
        cur = m["o"].get(r["store"])
        unpaid = (r["tax"] or "") == "unpaid"
        # each store's cheapest tax-paid offer (an unpaid one only when the store has nothing else)
        if cur is None or (cur["x"] and not unpaid) or (cur["x"] == unpaid and r["last_price"] < cur["p"]):
            plan = db.installment(r)
            m["o"][r["store"]] = {
                "s": r["store"], "p": round(r["last_price"]), "u": r["url"],
                "w": round(r["last_list_price"]) if r["last_list_price"] and r["last_list_price"] > r["last_price"] else None,
                "i": installments.encode(plan) if plan else None,
                "f": False, "x": unpaid,
            }
            if len(r["title"]) < len(m["t"]) and not unpaid:
                m["t"] = r["title"]            # the shortest title reads best
    # the lowest price of each model per day, over the last 30 days
    days: dict[str, dict[int, float]] = {}
    for key, price, ts in db.con.execute(
            "SELECT p.key, p.price, p.ts FROM prices p JOIN products r ON r.key=p.key "
            "WHERE r.category='mobiles' AND p.ts>=?", (now - HISTORY_DAYS * 86400,)):
        mk = key_model.get(key)
        if mk:
            d = ts // 86400
            cur = days.setdefault(mk, {})
            cur[d] = min(cur.get(d, price), price)
    out_models = []
    for mk, m in models.items():
        offers = sorted(m["o"].values(), key=lambda o: o["p"])
        low = offers[0]["p"]
        offers = [o for o in offers if o["p"] <= low * 1.8]     # a much dearer "same" phone is another variant
        for o in offers:      # a big "was" price while another store sells it for the same or less: fake
            o["f"] = bool(o["w"] and (o["w"] - o["p"]) / o["w"] >= 0.2 and any(
                x is not o and not x["x"] and o["p"] * 0.55 <= x["p"] <= o["p"] for x in offers))
        hist = sorted(days.get(mk, {}).items())
        out_models.append({"k": mk, "id": db.model_id(mk), "t": m["t"], "b": m["b"], "o": offers,
                           "h": [[d * 86400, round(p)] for d, p in hist]})
    out_models.sort(key=lambda m: (-len(m["o"]), m["o"][0]["p"]))
    idx = market.index(db, now=now)
    rank = market.store_ranking(db, now=now)
    fakes = market.fake_discounts(db, now=now)
    return {
        "at": now,
        "bot": os.getenv("BOT_USERNAME", "MobileDealsEG_bot"),
        "labels": STORE_LABELS,
        "banks": list(installments.BANKS),
        "models": out_models,
        "index": {"windows": [list(w) for w in idx["windows"]], "series": [[t, round(v, 3)] for t, v in idx["series"]],
                  "brands": [list(b) for b in idx["brands"]]},
        "rank": {"models": rank["models"], "stores": [list(s) for s in rank["stores"]],
                 "fake": [list(f) for f in market.fake_by_store(db, now=now)]},
        "fakes": [{"t": f["row"]["title"], "s": f["row"]["store"], "u": f["row"]["url"], "p": round(f["row"]["last_price"]),
                   "w": round(f["was"]), "c": round(f["claimed"]), "os": f["other_store"], "op": round(f["other_price"]),
                   "ou": f["other_url"]} for f in fakes[:40]],
    }


def write(db, folder: str) -> str:
    """Write <folder>/data.json (atomically) and return its path."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "data.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(build(db), f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)
    return path
