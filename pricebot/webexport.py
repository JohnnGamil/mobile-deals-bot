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


from .verify import ram_gb  # noqa: E402
from .links import JFORCE_ID, NOON_AFF_CAMPAIGN, NOON_AFF_ID, NOON_AFF_SOURCE  # noqa: E402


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
                "f": False, "x": unpaid, "_k": r["key"], "z": 1 if r["key"].startswith("amazon:pz-") else None, "_r": ram_gb(r["title"]),
                "a": round((now - r["last_seen"]) / 3600) if now - r["last_seen"] >= 3 * 3600 else 0,   # hours old
            }
            if len(r["title"]) < len(m["t"]) and not unpaid:
                m["t"] = r["title"]            # the shortest title reads best
    # the lowest price of each model per day, over the last 30 days
    days: dict[str, dict[int, float]] = {}
    before: dict[str, tuple[int, float]] = {}       # each listing's price as it stood a day ago (same store)
    lowest: dict[str, float] = {}                   # and the least it asked in the two weeks before that
    cutoff = now - 20 * 3600
    for key, price, ts in db.con.execute(
            "SELECT p.key, p.price, p.ts FROM prices p JOIN products r ON r.key=p.key "
            "WHERE r.category='mobiles' AND p.ts>=?", (now - HISTORY_DAYS * 86400,)):
        if ts <= cutoff and (key not in before or ts > before[key][0]):
            before[key] = (ts, price)
        if now - 14 * 86400 <= ts <= cutoff:
            lowest[key] = min(lowest.get(key, price), price)
        mk = key_model.get(key)
        if mk:
            d = ts // 86400
            cur = days.setdefault(mk, {})
            cur[d] = min(cur.get(d, price), price)
    out_models = []
    for mk, m in models.items():
        for o in m["o"].values():
            key = o.pop("_k")
            was = before.get(key, (0, 0))[1]
            if was > o["p"] >= lowest.get(key, 0) * 0.995:
                was = 0                            # raised, then brought back to what it was: not today's drop
            o["y"] = round(was) if was and round(was) != o["p"] else None   # the same store's price yesterday
        offers = sorted(m["o"].values(), key=lambda o: o["p"])
        low = offers[0]["p"]
        offers = [o for o in offers if o["p"] <= low * 1.8]     # a much dearer "same" phone is another variant
        # one key, several RAM sizes (4/128 and 6/128): each offer says its RAM, the title says none
        rams = {o["_r"] for o in offers if o["_r"]}
        for o in offers:
            r_ = o.pop("_r")
            if len(rams) > 1 and r_:
                o["r"] = r_
        if len(rams) > 1:
            m["t"] = re.sub(r"(?<![\d.])\d{1,2}\s*(?:gb)?\s*/\s*(\d{2,4})(?!\d)", r"\1", m["t"], flags=re.I)
        for o in offers:      # a big "was" price while another store sells it for the same or less: fake
            o["f"] = bool(o["w"] and (o["w"] - o["p"]) / o["w"] >= 0.2 and any(
                x is not o and not x["x"] and o["p"] * 0.55 <= x["p"] <= o["p"] for x in offers))
        hist = sorted(days.get(mk, {}).items())
        clean = display_name(mk, [m["t"]])          # "Oppo Reno 16F 5G 256GB", not a store's marketing line
        out_models.append({"k": mk, "id": db.model_id(mk), "t": clean or m["t"], "b": m["b"], "o": offers,
                           **({"n": m["t"]} if clean else {}),                 # the store's words, for search
                           "h": [[d * 86400, round(p)] for d, p in hist]})
    out_models.sort(key=lambda m: (-len(m["o"]), m["o"][0]["p"]))
    idx = market.index(db, now=now)
    rank = market.store_ranking(db, now=now)
    fakes = market.fake_discounts(db, now=now)
    stores = {}
    for name in STORE_LABELS:                      # is each store working, paused, or failing, and since when
        try:
            st = json.loads(db.meta_get(f"health:{name}", "") or "{}")
        except ValueError:
            st = {}
        last = st.get("last") or {}
        if not last:
            continue
        paused = float(db.meta_get(f"blocked:{name}", "0") or 0)
        stores[name] = {"v": last.get("verdict"), "at": last.get("at"), "n": last.get("products", 0),
                        "ok": st.get("ok_at"), "until": round(paused) if paused > now else None}
    return {
        "at": now,
        "stores": stores,
        "bot": os.getenv("BOT_USERNAME", "MobileDealsEG_bot"),
        "jf": JFORCE_ID,          # Jumia links in the app carry the owner's Jumia Force code
        "nf": ("utm_source=%s&utm_medium=%s&utm_campaign=%s" % (NOON_AFF_SOURCE, NOON_AFF_ID, NOON_AFF_CAMPAIGN)
               if NOON_AFF_ID else ""),   # ... and noon links the owner's noon Affiliates code
        "af": os.getenv("AMAZON_TAG", "").strip(),   # ... and Amazon links the owner's Tracking ID, once there is one
        "labels": STORE_LABELS,
        "banks": list(installments.BANKS), "banks2": list(installments.OTHER_BANKS), "companies": list(installments.COMPANIES),
        "models": out_models,
        "index": {"windows": [list(w) for w in idx["windows"]], "series": [[t, round(v, 3)] for t, v in idx["series"]],
                  "brands": [list(b) for b in idx["brands"]]},
        "rank": {"models": rank["models"], "stores": [list(s) for s in rank["stores"]],
                 "fake": [list(f) for f in market.fake_by_store(db, now=now)]},
        "fakes": [{"t": f["row"]["title"], "s": f["row"]["store"], "u": f["row"]["url"], "p": round(f["row"]["last_price"]),
                   "w": round(f["was"]), "c": round(f["claimed"]), "os": f["other_store"], "op": round(f["other_price"]),
                   "ou": f["other_url"]} for f in fakes[:40]],
    }


def write(db, folder: str, deals=None) -> str:
    """Write <folder>/data.json (atomically) and return its path."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "data.json")
    tmp = path + ".tmp"
    data = build(db)
    data["search"] = write_search(db, folder)      # first, so data.json never points at missing files
    data["deals"] = deals() if deals else {"phones": [], "all": []}
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)
    return path


# ---------- search over every product (not only phones), split so a search downloads a few small files ----------
# s/c/<n>.json  products n*CHUNK .. (n+1)*CHUNK-1: [title, price, store#, url tail, was, category#, stores]
# s/i/<hex of a word's first two letters>.json  {word: [product ids, delta-coded]}
# Product ids run by category then price, so the cheapest of a category come first.
CHUNK = 400
STOP = {"من", "مع", "في", "على", "او", "و", "the", "for", "with", "and", "of", "to", "in", "by", "-", "x"}
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_WORD = re.compile(r"[0-9a-z\u0621-\u063a\u0641-\u064a]+")


def norm(text: str) -> str:
    """The same normalisation as the app's norm(): lower case, one form of alef/ya/ta marbuta, Latin digits."""
    t = (text or "").lower().translate(_DIGITS)
    t = re.sub("[أإآ]", "ا", t).replace("ى", "ي").replace("ة", "ه").replace("ـ", "")
    return t


def words(text: str) -> list[str]:
    out = []
    for w in _WORD.findall(norm(text)):
        if len(w) >= 5 and w.startswith("ال"):
            w = w[2:]                      # "الثلاجه" and "ثلاجه" are the same word
        if len(w) >= 2 and w not in STOP:
            out.append(w)
    return out


def key_of(word: str) -> str:
    return "".join(f"{ord(c):x}" for c in word[:2])


def build_search(db, now: int | None = None, offers: list | None = None,
                 kinds: dict | None = None) -> tuple[dict, list[list], dict[str, dict[str, list[int]]]]:
    """offers, when given, is filled in step with the records: each product's cheapest price at every store that sells it,
    [[store, price, link], ...] cheapest first (the browse lists show them; the search chunks stay small without)."""
    from .arname import exact_name, kinds_of
    from .spellings import for_app, size_tokens
    from .stores import STORE_LABELS
    now = now or int(time.time())
    con = db.reader()                      # the whole catalogue: on its own connection, the bot never waits on it
    try:
        rows = con.execute(
            "SELECT store, title, url, last_price, last_list_price, category, norm FROM products "
            "WHERE last_seen>=? AND last_price>0 ORDER BY last_price", (now - 2 * 86400,)).fetchall()
    finally:
        if con is not db.con:
            con.close()
    stores = sorted(STORE_LABELS)
    bases: dict[str, str] = {}
    for r in rows:                         # each store's usual link start, cut from every link
        if r["store"] not in bases and r["url"].count("/") >= 3:
            bases[r["store"]] = r["url"][:r["url"].index("/", 8) + 1]
    groups: dict[str, dict] = {}
    for r in rows:                         # one entry per product: its cheapest offer, and how many stores sell it
        g = groups.get(r["norm"] or r["title"])
        if g is None:
            groups[r["norm"] or r["title"]] = {"r": r, "s": {r["store"]}, "o": {r["store"]: r}}
        else:
            g["s"].add(r["store"])
            g["o"].setdefault(r["store"], r)      # rows come cheapest first: the store's cheapest listing
    cats = sorted({g["r"]["category"] or "" for g in groups.values()})
    items = sorted(groups.values(), key=lambda g: (g["r"]["category"] or "", g["r"]["last_price"]))
    records, index = [], {}
    names: dict[str, int] = {}             # what each English title is, in Arabic: a number into this list
    of_kind: dict[int, list[int]] = {}     # row of the dictionary -> the products that are that thing, not something for it
    for i, g in enumerate(items):
        r = g["r"]
        base = bases.get(r["store"], "")
        url = r["url"][len(base):] if base and r["url"].startswith(base) else r["url"]
        was = round(r["last_list_price"]) if r["last_list_price"] and r["last_list_price"] > r["last_price"] else 0
        records.append([r["title"][:110], round(r["last_price"]), stores.index(r["store"]) if r["store"] in stores else -1,
                        url, was, cats.index(r["category"] or ""), len(g["s"])])
        name = exact_name(r["title"], r["category"])
        if name:
            records[-1].append(names.setdefault(name, len(names)))
        for k in kinds_of(r["title"], name):
            of_kind.setdefault(k, []).append(i)
        if offers is not None:
            offers.append([[stores.index(st) if st in stores else -1, round(o["last_price"]),
                            o["url"][len(bases.get(st, "")):] if bases.get(st) and o["url"].startswith(bases[st]) else o["url"]]
                           for st, o in g["o"].items()][:8])
        for w in {*words(r["title"]), *size_tokens(r["title"]), *(words(name) if name else ())}:
            index.setdefault(key_of(w), {}).setdefault(w, []).append(i)
    for shard in index.values():           # delta-coded: smaller files
        for w, ids in shard.items():
            shard[w] = [ids[0]] + [b - a for a, b in zip(ids, ids[1:])]
    starts = [next(i for i, r in enumerate(records) if r[5] == c) for c in range(len(cats))]
    meta = {"chunk": CHUNK, "n": len(records), "stores": stores, "bases": bases, "cats": cats, "starts": starts,
            "syn": for_app(), "names": list(names), "kinds": sorted(k for k, v in of_kind.items() if len(v) >= 3)}
    if kinds is not None:
        kinds.update({k: [v[0]] + [b - a for a, b in zip(v, v[1:])] for k, v in of_kind.items() if len(v) >= 3})
    return meta, records, index


# the browse lists (a section picked with no search words): the things themselves, not their parts and covers
BROWSE_TOP, BROWSE_PER_BRAND = 300, 40
_ACC = re.compile(r"(?i)\b(?:keyboard|sticker|skin|charger|adapt[eo]r|case|cover|bags?|battery|protector|stand|mouse|cables?"
                  r"|replacement|hinge|cooling pad|sleeve|backpack|parts?|spare|remote|bracket|mount|holder|strap|band"
                  r"|filters?|hose|gasket|knob|shelf|lens cap|tripod)\b|جراب|شاحن|كابل|حامل|استاند|ريموت|شنط|حقيب|اسكرين|لزق|غيار")
_NOT_BRAND = {"new", "original", "the", "for", "laptop", "smart", "wireless", "portable", "pack", "set", "kit", "mini",
              "pro", "max", "gaming", "digital", "electric", "automatic", "stainless", "premium", "high", "black", "white",
              "renewed", "generic", "refurbished"}
_FOLD = {"ipad": "Apple", "iphone": "Apple", "macbook": "Apple", "airpods": "Apple", "galaxy": "Samsung"}
_UPPER = {k: k.upper() for k in ("asus", "msi", "hp", "lg", "tcl", "jbl", "aoc", "jac", "zte", "dji", "ugreen")}


def brand_of(title: str) -> str:
    """The first word of a store title is nearly always the maker ("Lenovo IdeaPad...", "HP 15..."): "" when it isn't one."""
    w = re.sub(r"[^A-Za-z0-9&+-]", "", (title.split() or [""])[0])
    if len(w) < 2 or not re.search(r"[A-Za-z]", w) or w.lower() in _NOT_BRAND or re.search(r"\d{2,}", w):
        return ""
    return _FOLD.get(w.lower()) or _UPPER.get(w.lower()) or (w.upper() if len(w) <= 2 else w[0].upper() + w[1:].lower())


# the picker on the prices page: each kind of thing, the section it lives in, the words that make it that thing
# (not a part of it, or something else filed in the same section) and the least it can cost
TILES = {
    "laptop": ("لابتوب وكمبيوتر", r"laptop|notebook|لابتوب|macbook|ideapad|vivobook|thinkpad|thinkbook|pavilion|victus|omen"
               r"|inspiron|vostro|latitude|aspire|nitro|zenbook|\btuf\b|\brog\b|legion|probook|elitebook|chromebook|expertbook"
               r"|modern 1[45]|\bloq\b|yoga", 8000),
    "tablet": ("تابلت", r"\btab\b|\bpad\b|ipad|tablet|تابلت|matepad|redmi pad|xiaomi pad", 3000),
    "tv": ("تلفزيونات", r"\btv\b|television|تلفزيون|تليفزيون|شاشة", 3000),
    "fridge": ("ثلاجات وديب فريزر", r"refrigerator|fridge|freezer|ثلاجة|ثلاجه|فريزر", 5000),
    "washer": ("غسالات", r"washing machine|washer|dishwasher|غسالة|غساله", 4000),
    "audio": ("سماعات وصوتيات", r"earbuds|ear ?phones?|head ?phones?|headset|airpods|buds|speaker|soundbar|سماع|مكبر صوت|ساوند", 300),
    "watch": ("ساعات ذكية", r"watch|\bband\b|\bfit\b|ساعة|ساعه", 800),
}
_NOT_IT = re.compile(r"(?i)water dispenser|dispenser|مبرد مياه|receiver|رسيفر|ريسيفر|\bstick\b|projector|بروجيكتور"
                     r"|شاشة (?:لابتوب|ثانية|محمولة|ألعاب)|شاشة ألعاب|شاشة جيمنج|شاشة مكتب|شاشة كمبيوتر|dryer|air styler|\bradio\b|راديو|\bcar\b|vr box|glasses|نضار|monitor|screen extender|digital notebook"
                     r"|note taking|drawing|\bssd\b|\bram\b|memory|tv box|streaming|organi[sz]er|\bbins?\b|folio|pencil"
                     r"|stylus|\bpen\b|tempered|screen protect|\bfilm\b|كفر|refurbished|renewed|مجدد|\bloop\b"
                     r"|\bfor (?:apple |samsung |galaxy |huawei )?watch|audio interface|ترابيزة|طاولة|شاشة لمس محمولة")


_SIZES = re.compile(r"(?i)\d+\s*(?:gb|tb|جيجا\w*|تيرا\w*)[\s,+-]*(?:l?p?ddr\d\w*|nvme|m\.2|pcie|unified)?[\s,+-]*(?:ram|ssd|memory)\b")
_MONITOR = re.compile(r"(?i)جيمينج|viewsonic|فيو ?سونيك|للعناية بالعين|شاشة ستاندرد|\b(?:19|2[0-7])(?:\.\d)?[\s-]*(?:بوص|inch|\")")


def is_tile(key: str, section: str | None, title: str, price: float) -> bool:
    """Is it that kind of thing itself (a tablet, not the pen and the bag filed with the tablets)?"""
    where, words, least = TILES[key]
    if key == "laptop":
        title = _SIZES.sub(" ", title)             # "16GB RAM, 512GB SSD" is what's in it, not a memory stick
    if key == "tv" and _MONITOR.search(title):
        return False
    return (section == where and price >= least and bool(re.search(words, title, re.I)) and not _ACC.search(title)
            and not _NOT_IT.search(title))


def build_browse(records: list[list], cats: list[str], offers: list | None = None, meta_names: list[str] = ()) -> dict[str, dict]:
    """For each tile: those things themselves (not their parts and covers), sold by the most stores first, and the
    top makers each with a list of its own, so picking one maker still finds plenty. Each item is its record, then
    every store's price (when offers is given) and a short Arabic line for an English title."""
    from collections import Counter
    from .ardesc import describe
    at = {id(r): i for i, r in enumerate(records)}
    out = {}
    for key, (section, _, _) in TILES.items():
        if section not in cats:
            continue
        c = cats.index(section)
        real = sorted((r for r in records if r[5] == c and is_tile(key, section, r[0], r[1])), key=lambda r: (-r[6], r[1]))
        if not real:
            continue
        makers = Counter(b for b in (brand_of(r[0]) for r in real) if b)
        brands = [b for b, n in makers.most_common(8) if n >= 3]
        keep = real[:BROWSE_TOP]
        seen = {id(r) for r in keep}
        for b in brands:
            for r in [r for r in real if brand_of(r[0]) == b][:BROWSE_PER_BRAND]:
                if id(r) not in seen:
                    seen.add(id(r)); keep.append(r)
        out[key] = {"brands": brands, "n": len(real),
                    "items": [r[:7] + [offers[at[id(r)]] if offers else [], describe(r[0], key) or (meta_names[r[7]] if len(r) > 7 else "")] for r in keep]}
    return out


def write_search(db, folder: str) -> dict:
    """Write s/ (replacing the old one) and return the meta the app needs to read it."""
    import shutil
    offers: list = []
    kinds: dict = {}
    meta, records, index = build_search(db, offers=offers, kinds=kinds)
    tmp = os.path.join(folder, "s.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.join(tmp, "c"))
    os.makedirs(os.path.join(tmp, "i"))
    os.makedirs(os.path.join(tmp, "k"))
    os.makedirs(os.path.join(tmp, "t"))
    for k, ids in kinds.items():           # s/t/<row of the dictionary>.json: the products that are that thing
        with open(os.path.join(tmp, "t", f"{k}.json"), "w", encoding="utf-8") as f:
            json.dump(ids, f, separators=(",", ":"))
    for key, b in build_browse(records, meta["cats"], offers, meta["names"]).items():
        with open(os.path.join(tmp, "k", f"{key}.json"), "w", encoding="utf-8") as f:
            json.dump(b, f, ensure_ascii=False, separators=(",", ":"))
    for n in range(0, len(records), CHUNK):
        with open(os.path.join(tmp, "c", f"{n // CHUNK}.json"), "w", encoding="utf-8") as f:
            json.dump(records[n:n + CHUNK], f, ensure_ascii=False, separators=(",", ":"))
    for key, shard in index.items():
        with open(os.path.join(tmp, "i", f"{key}.json"), "w", encoding="utf-8") as f:
            json.dump(shard, f, ensure_ascii=False, separators=(",", ":"))
    _swap_dir(tmp, os.path.join(folder, "s"))
    return meta


def _swap_dir(tmp: str, final: str, tries: int = 5, wait: float = 3.0) -> None:
    """Put the new folder in place of the old one. On Windows a rename fails while anything has a file open inside
    (the hourly publish copying it, the antivirus): try a few times, then copy over the old one instead."""
    import shutil
    import time
    old = final + ".old"
    for _ in range(tries):
        shutil.rmtree(old, ignore_errors=True)
        try:
            if os.path.exists(final):
                os.replace(final, old)
            try:
                os.replace(tmp, final)
            except OSError:
                if not os.path.exists(final) and os.path.exists(old):
                    os.replace(old, final)          # put the old one back: never leave no folder at all
                raise
            shutil.rmtree(old, ignore_errors=True)
            return
        except PermissionError:
            time.sleep(wait)
    shutil.copytree(tmp, final, dirs_exist_ok=True)   # same file names: every file the new data.json needs is there
    shutil.rmtree(tmp, ignore_errors=True)


def todays_drops(models: list[dict]) -> list[dict]:
    """Phones whose cheapest store cut its own price since yesterday (a cheaper store showing up is no drop):
    at least 100 EGP and 2%, under 50% (more is a listing error). Biggest cut first. Same rule as the app's tab."""
    out = []
    for m in models:
        o = m["o"][0]
        before = o.get("y")
        if not before:
            continue
        d = before - o["p"]
        if d >= 100 and 0.02 <= d / before < 0.5:
            out.append({"t": m["t"], "s": o["s"], "u": o["u"], "now": o["p"], "before": before, "pct": d / before * 100})
    return sorted(out, key=lambda x: -x["pct"])


def upgrade_pairs(models: list[dict], margin: float = 0.03) -> list[dict]:
    """Phones whose newer generation (same storage) costs at most `margin` more than the older one, or less:
    buying the old one is money for nothing. Cheapest newer-vs-older first."""
    from .verify import next_model
    by_key = {m["k"]: m for m in models}
    out = []
    for m in models:
        nk = next_model(m["k"])
        n = by_key.get(nk) if nk else None
        if not n:
            continue
        old, new = m["o"][0], n["o"][0]
        d = new["p"] - old["p"]
        if d <= old["p"] * margin and new["p"] >= old["p"] * 0.6:    # far cheaper is another class of phone
            out.append({"old": m["t"], "new": n["t"], "op": old["p"], "np": new["p"], "s": new["s"], "u": new["u"],
                        "d": d})
    return sorted(out, key=lambda x: x["d"] / x["op"])


_SUFFIX_WORD = r"(?=plus|pro|lite|max|ultra)"
_NAME_TOKENS = re.compile(rf"[a-z]\d+[a-z]{_SUFFIX_WORD}|\d+[a-z]{_SUFFIX_WORD}|"      # x7e+plus, 16s+pro
                          r"promax|proplus|pro|plus|max|ultra|lite|fe|mini|edge|note|play|go|slim|spark|camon|pova|pop|"
                          r"hot|smart|reno|iphone|air|fold|flip|gt|nova|pura|mate|narzo|find|magic|5g|4g|"
                          r"[a-z]\d+(?:[a-z](?![a-z]))?|\d+(?:[a-z](?![a-z]))?|[a-z]+")
_NAME_WORDS = {"promax": "Pro Max", "proplus": "Pro+", "fe": "FE", "gt": "GT", "5g": "5G", "4g": "4G", "iphone": "iPhone"}
_BRAND_NAMES = {"samsung": "Samsung Galaxy", "apple": "", "honor": "Honor", "oppo": "Oppo", "vivo": "Vivo",
                "realme": "Realme", "tecno": "Tecno", "infinix": "Infinix", "huawei": "Huawei", "nokia": "Nokia",
                "motorola": "Motorola", "hmd": "HMD", "itel": "itel", "nothing": "Nothing", "google": "Google Pixel"}


def display_name(key: str, titles: list[str]) -> str | None:
    """'oppo|reno16f5g|256' -> 'Oppo Reno 16F 5G 256GB': one clean name per model, whatever each store wrote."""
    parts = key.split("|")
    if len(parts) < 3:
        return None
    b, mod, gb = parts[0], parts[1], parts[2]
    if b == "xiaomi":       # the key says Xiaomi; the phone is a Redmi or a Poco: the key or the titles say which
        head = re.match(r"xiaomi|redmi|poco", mod)
        if head:
            brand, mod = head.group(0).title(), mod[head.end():]
        else:
            low = " ".join(titles).lower()
            votes = {"Redmi": low.count("redmi") + low.count("ريدمي"), "Poco": low.count("poco") + low.count("بوكو")}
            brand = max(votes, key=votes.get) if max(votes.values()) else "Xiaomi"
    elif b in _BRAND_NAMES:
        brand = _BRAND_NAMES[b]
        mod = re.sub(rf"^{b}", "", mod)
    else:
        return None
    net = re.search(r"[45]g$", mod)          # "6005g" is Honor 600 5G, "a175g" Galaxy A17 5G
    if net:
        mod = mod[:net.start()]
    toks = _NAME_TOKENS.findall(mod) + ([net.group(0)] if net else [])
    if not toks or "".join(toks) != mod + (net.group(0) if net else ""):
        return None
    words = []
    for t in toks:
        if t in _NAME_WORDS:
            words.append(_NAME_WORDS[t])
        elif re.fullmatch(r"[a-z]\d+[a-z]?", t):                 # a07, x7e, s26, c100i
            words.append(t[0].upper() + t[1:])
        elif re.fullmatch(r"\d+[a-z]", t):                       # 16f, 15c, 17t, 60i
            words.append(t[:-1] + (t[-1] if t[-1] in "ie" else t[-1].upper()))
        elif t in ("fold", "flip") and b == "samsung":
            words.append("Z " + t.title())
        else:
            words.append(t.title() if not t.isdigit() else t)
    size = int(gb) if gb.isdigit() else 0
    storage = "" if not size else (f"{size // 1024}TB" if size >= 1024 else f"{size}GB")
    return " ".join(w for w in [brand, *words, storage, "(مجدد)" if parts[-1] == "used" else ""] if w)
