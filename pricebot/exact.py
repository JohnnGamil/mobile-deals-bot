"""The exact gadget a search names: a watch, earbuds, a tablet, a MacBook, a console or a graphics card.

Stores write one name for a whole family: "Galaxy Buds 4" is in the title of the Buds 4 Pro, "Redmi Watch 5" in that of
the Watch 5 Active, and "AirPods Pro 3" in that of a case for them. The cheapest of all those isn't the price of what was
asked. Here the search and each title are read the same way, into (family, number, versions), and only the same ones stay.
Phones have their own keys (verify.py); this is for the rest.
"""
from __future__ import annotations

import re
import statistics
from typing import NamedTuple

# family -> its names, once Arabic is written in Latin letters
_FAMILIES = {
    "airpods": r"air ?pods?",
    "buds": r"(?:ear)?buds",
    "watch": r"watch",
    "band": r"band(?![a-z])",
    "tab": r"tab(?![a-z])",
    "ipad": r"i ?pad",
    "pad": r"pad(?![a-z])",
    "macbook": r"mac ?book",
    "playstation": r"playstation|ps(?=\s?[2-6](?!\d))",
    "xbox": r"xbox(?: series)?",
    "switch": r"nintendo switch|switch(?= [2-4](?!\d))",
    "rtx": r"[rg]tx",
}
# versions of one thing that are sold as another thing, at another price
_VERSIONS = ("pro", "max", "ultra", "plus", "fe", "lite", "mini", "classic", "active", "se", "air", "neo", "play", "fit", "gt",
             "ti", "super", "oled", "one", "slim", "portal", "kids", "cellular", "x", "s", "turbo", "essential")
_ONLY = {"xbox": {"x", "s", "one"}, "rtx": {"ti", "super"}, "switch": {"oled", "lite"}, "playstation": {"pro", "slim", "portal"}}
_NOT_FOR = {"x", "s", "one", "ti", "super", "oled", "portal", "slim"}          # these belong to the families above only
_SAME = {"playstation": {"slim"}}                                       # a PS5 Slim is what a "PS5" is now
# nobody sells the thing itself for less: a game, a copy, a mistake
_FLOOR = {"airpods": 3000, "ipad": 8000, "macbook": 15000, "xbox": 8000, "switch": 6000, "switch2": 15000,
          "playstation": 5000, "playstation5": 20000}
_WORDS = [(r"ماك ?بوك|مكبوك", "macbook"), (r"(?:ايديا|ثينك|ايدا) ?باد", "ideapad"), (r"اي ?باد|ايباد", "ipad"), (r"(?:اير|ايير) ?بودز?", "airpods"),
          (r"ايربودز?", "airpods"), (r"ب[وا]دز", "buds"), (r"واتش|ووتش|وتش|ساعه", "watch"), (r"باند", "band"), (r"تاب", "tab"), (r"باد", "pad"),
          (r"بلاي ?ستيشن|بليستيشن|بلايستشن|play ?station", "playstation"), (r"اكس ?بوكس", "xbox"), (r"سويتش", "switch"),
          (r"نينتندو|ننتندو", "nintendo"), (r"كلاسيكي?", "classic"), (r"اكتي?ف", "active"), (r"ميني", "mini"), (r"فيت", "fit"),
          (r"سيريس|سيريز|سلسله", "series"), (r"اس اي", "se"), (r"سليم", "slim"), (r"بلاي", "play"), (r"كيدز", "kids")]
_WORDS = [(re.compile(rf"(?<![\u0621-\u064a])(?:ال)?(?:{a})(?![\u0621-\u064a])"), f" {b} ") for a, b in _WORDS]
# how the family may be written in a title (normalised), to look it up
_SPELLED = {"airpods": ("airpods", "air pods", "ايربودز", "اير بودز"), "buds": ("buds", "بودز", "بادز"),
            "watch": ("watch", "واتش", "ووتش", "ساعه"), "band": ("band", "باند"), "tab": ("tab", "تاب"),
            "ipad": ("ipad", "ايباد", "اي باد"), "pad": ("pad", "باد"), "macbook": ("macbook", "mac book", "ماك بوك", "ماكبوك"),
            "playstation": ("playstation", "play station", "ps", "بلايستيشن", "بلاي ستيشن"), "xbox": ("xbox", "اكس بوكس"),
            "switch": ("switch", "سويتش"), "rtx": ("rtx", "gtx")}
_BETWEEN = (r"(?:[\s\-,(]*(?<![a-z])(?:smart|galaxy|samsung|apple|series|gen(?:eration)?|the|huawei|xiaomi|redmi|sony|honor|ps5|geforce|سمارت|ذكيه|سامسونج|"
            r"ابل|شاومي|هواوي|سوني|هونر|اصدار|الجيل|لاسلكيه)(?![a-z\u0621-\u064a]))*[\s\-,(]*")
_V = "|".join(_VERSIONS)
_AFTER = r"(?:[\s\-,]*(?:اصدار|edition|gen|\d{2}\s*(?:mm|مم|ملم|مل)|gps|5g|lte|wi-?fi)?[\s\-]*(?<![a-z])(" + _V + r")(?![a-z]))?"
_READ = {f: re.compile(rf"(?<![a-z])(?:{rx})" + _BETWEEN + rf"((?:(?<![a-z])(?:{_V})(?![a-z0-9])[\s\-]*)*)" + _BETWEEN +
                       r"(?:(?<![a-z])([ams]?\d{1,2}(?:\d\d(?=\D|$))?)(?![\d.]|\s*(?:mm|مم|ملم|مل|inch|بوصه|انش|gb|جيجا|ميكروفون|سماع|ساع|mic|hours?|pcs|قطع|في ))(?:st|nd|rd|th)?)?"
                       + _AFTER * 3) for f, rx in _FAMILIES.items()}
_FOR = re.compile(r"متوافق|compatible|(?<![a-z])for(?![a-z])|مناسب|لاجهزه|لجهاز|لساعه|لسماع|للتابلت|بديل|شبه اصلي|هاي ?كوبي|كوبي|copy|"
                  r"protector|استيك|حزام ساعه|سوار ساعه|حمايه الشاشه|فيلم|(?<![\u0621-\u064a])ل(?:هواوي|سامسونج|شاومي|ابل|هونر|ساعات)")
_CARRIED = re.compile(r"(?<![a-z])(?:case|cover|strap|sleeve|skin|charger|cable|stand|folio|keyboard|pencil)(?![a-z])|جراب|كفر|حافظه|غطاء|"
                      r"واقي|شاحن|كابل|قاعده|حامل|سكرين|محول|adapter|لعبه|العاب|بطاقه|كارت شحن|اشتراك|رصيد|gift card|دراع|ذراع|يد تحكم|controller|(?<![a-z])games?(?![a-z])")
# what may be said of a console besides its name; "fc 26 ps5" is a game
_CONSOLE_WORD = re.compile(r"digital|disc|standard|edition|console|version|international|ديجيتال|رقمي\w*|نسخه|النسخه|اصدار|سي دي|cd|ديسك|جهاز|كونسول|\d+ ?(?:tb|gb|تيرا|جيجا)|"
                           r"تيرا|جيجا|white|black|ابيض|اسود|استيراد|مستعمل|جديد|فات|fat|microsoft|مايكروسوفت|new|samsung")
_WITH = re.compile(r"(?<![a-z])with(?![a-z])|(?<![\u0621-\u064a])(?:مع|بحزام|بسوار)(?![\u0621-\u064a])|\+|هدي")


class Thing(NamedTuple):
    family: str
    number: str
    versions: frozenset


def _latin(text: str) -> str:
    from .catalog import normalize_text
    from .verify import _ascii_names
    t = re.sub(r"تيتانيوم", " titanium ", re.sub(r"[اأ]?لو?منيوم", " aluminium ", normalize_text(text)))      # "نيو" isn't a Neo in them
    for rx, word in _WORDS:
        t = rx.sub(word, t)
    t = re.sub(r"(?:سوني|sony) (?=[2-6](?:\s|$))", "playstation ", t)
    t = re.sub(r"(?<![\u0621-\u064a])ام ?(?=\d(?!\d))", "m", t)
    t = re.sub(r"(watch|buds|band|tab|pad|ps|playstation|airpods) ?(\d{1,2})(?!\d)", r"\1 \2", _ascii_names(t))
    return re.sub(r"\s+", " ", t.replace("+", " plus "))


def _read(text: str) -> list[tuple[Thing, int]]:
    out = []
    for family, rx in _READ.items():
        for m in rx.finditer(text):
            words = set(re.findall(r"[a-z]+", m.group(1) or "")) | {w for w in m.groups()[2:] if w}
            words = {w for w in words if (w in _ONLY[family] if family in _ONLY else w not in _NOT_FOR)}
            out.append((Thing(family, m.group(2) or "", frozenset(words)), m.start()))
    return out


def named_thing(query: str) -> Thing | None:
    """"جالكسي بودز 4 برو" -> buds, 4, {pro}. None: no such family, or nothing that says which one of it."""
    text = _latin(query)
    if _CARRIED.search(text) or _FOR.search(text):                    # a case for one
        return None
    if re.fullmatch(r"\s*(?:nintendo )?(?:playstation|xbox|switch)\s*", text):          # just "بلايستيشن"
        return _read(text)[0][0] if _read(text) and "switch" not in text else None
    best = max((t for t, _ in _read(text)), key=lambda t: (bool(t.number), len(t.versions)), default=None)
    if best is None or "portal" in best.versions or not (best.number or best.versions or best.family in ("airpods", "macbook") and re.search("airpods|macbook", query.lower())):
        return None
    return best


def is_it(want: Thing, title: str, brand: str | None = None) -> bool:
    """Is this title that thing itself, not another version of it and not something for it?"""
    text = _latin(title)
    found = [(t, at) for t, at in _read(text) if t.family == want.family]
    if not found:
        return False
    head = _WITH.split(text, maxsplit=1)[0]
    if want.family == "playstation" and re.search(r"slim|digital|disc|console", head):    # "... Slim DualSense Controller Double Pack"
        head = head.replace("controller", "")
    if _FOR.search(text[:max(at for _, at in found) + 1]) or _CARRIED.search(head) or min(at for _, at in found) >= len(head):
        return False                                       # "Redmi Note 17 + Free Watch 5" is a phone
    if want.family == "watch" and not re.search(r"gps|cellular|titanium|تيتانيوم", head) and re.search(r"(?<![a-z])band(?![a-z])|سوار|حمايه شاشه|(?<![\u0621-\u064a])ل ?ساعات", head) or \
            want.family in ("playstation", "xbox", "switch") and re.search(r"وحده تحكم(?!.*(?:digital|رقمي))|^\W*(?:\w+ )?يد التحكم|راع تحكم|headset|سماعه|camera|كاميرا|(?<![a-z])ssd", head):
        return False
    if want.family in ("airpods", "ipad", "macbook"):                 # Apple's: "SKINARMA MECHA AirPods Pro 3" is a case
        first = re.match(r"\W*([a-z]{3,})", title.lower())
        if first and first.group(1) not in ("apple", "ipad", "macbook", "airpods", "renewed", "new", "used", "original"):
            return False
        if want.family == "airpods" and not re.search(r"apple|ابل|airpods", (title + " " + (brand or "")).lower().replace("أ", "ا").replace("آ", "ا")):
            return False                                               # shops call any earbuds "ايربودز"
    if want.family in ("ipad", "macbook"):                 # "iPad Air 2025 بشريحة M4", "ايباد 11": the number is anywhere in it
        if want.family == "macbook" and re.search(r"(?<![a-z])mini(?![a-z])", text):
            return False                                    # a Mac mini
        if want.number and not re.search(rf"(?<![a-z0-9]){want.number}(?![0-9])", text):
            return False
        others = {"air", "pro", "mini", "neo"} - want.versions if want.number.isdigit() or want.versions else set()
        said = set().union(*(t.versions for t, _ in found))
        return want.versions <= said and not said & others
    fine = _SAME.get(want.family, set())
    for t, _ in found:
        if want.number:
            if t.number == want.number and t.versions - want.versions <= fine and want.versions <= t.versions:
                return True
        elif want.versions <= t.versions and (t.number or want.family != "playstation"):
            return True
    # "سامسونج جالاكسي تاب 11 الترا ... Tab S11": the number elsewhere in it doesn't count
    return False


def _same_family(want: Thing, title: str, brand: str | None) -> bool:
    return is_it(Thing(want.family, "", frozenset()), title, brand) and \
        min(at for t, at in _read(_latin(title)) if t.family == want.family) < 45 and not _FOR.search(_latin(title))


def search(db, query: str, max_age: int) -> list | None:
    """The offers of the gadget a search names, however its title is written: "ساعة سامسونج 8" and "Galaxy Watch8" are one
    thing. When nobody sells it, others of its family (the answer says so). None: no gadget was named, search the words."""
    from .catalog import matches, query_terms
    want = named_thing(query)
    if want is None:
        return None
    text = _latin(query)                                   # the other words: the maker, a size, a colour
    m = next(m for m in _READ[want.family].finditer(text) if (m.group(2) or "") == want.number)
    rest = text[:m.start()] + " " + text[m.end():]
    between = re.sub(rf"(?<![a-z])(?:{_FAMILIES[want.family]}|{_V}|series|gen)(?![a-z0-9])|{re.escape(want.number) or '^'}(?![a-z0-9])", " ", m.group(0))
    rest = re.sub(r"(?<![a-z])(?:galaxy|جالكسي)(?![a-z])", "samsung", re.sub(r"[^\w\s.\"]", " ", rest + " " + between))
    rest = re.sub(r"(?<![\w])(?:series|gen|generation|ps5|ps4|nintendo|sony|smart|سمارت|ذكيه|الجيل|سعر|بكام|كام|جديد)(?![\w])", " ", rest)
    rest = re.sub(r"(?<![a-z])mi(?![a-z])", "xiaomi", rest)
    if want.family in ("playstation", "xbox", "switch") and _CONSOLE_WORD.sub(" ", rest).strip():
        return None
    terms = query_terms(rest) if rest.strip() else []
    number = re.sub(r"\D", "", want.number)
    near = [r for r in db._maybe([set(_SPELLED[want.family])], max_age) if r["category"] != "mobiles" and matches(r["title"], terms, r["norm"])]
    mine = [r for r in near if number in r["norm"] and is_it(want, r["title"] or "", r["brand"])]
    floor = _FLOOR.get(want.family + number, _FLOOR.get(want.family, 0))
    mine = [r for r in mine if r["last_price"] >= floor]
    if len(mine) >= 3:                       # a price far under the others' is an add-on or a mistake
        mid = statistics.median(r["last_price"] for r in mine)
        mine = [r for r in mine if r["last_price"] >= mid * (0.6 if want.family == "playstation" else 0.4)]
    if mine:
        return mine
    enough = lambda r: r["last_price"] >= max([floor] + [_FLOOR.get(t.family + t.number, 0) for t, _ in _read(_latin(r["title"]))
                                                         if t.family == want.family])
    others = [r for r in near if enough(r) and _same_family(want, r["title"] or "", r["brand"])]
    far = [(min((_far(want, t) for t, _ in _read(_latin(r["title"]))), default=999), r) for r in others]
    least = min((d for d, _ in far), default=999)                    # no S13: the S12
    return [r for d, r in far if d == least] if least < 999 else others


def _far(want: Thing, t: Thing) -> int:
    """How many numbers away: 1 for the S12 when the S13 was asked."""
    a, b = re.fullmatch(r"([a-z]?)(\d+)", want.number), re.fullmatch(r"([a-z]?)(\d+)", t.number)
    return abs(int(a.group(2)) - int(b.group(2))) if a and b and t.family == want.family and a.group(1) == b.group(1) else 999


def missing(query: str, rows) -> bool:
    """A gadget was named, and these are only others of its family."""
    want = named_thing(query)
    return bool(want and rows and not any(is_it(want, r["title"] or "", r["brand"]) for r in rows))


_MODEL = re.compile(r"(?<![a-z0-9])([a-z]{0,2}\d{1,3})(?![0-9])((?:[\s\-]*(?<![a-z])(?:pro|max|ultra|plus|fe|air|mini|lite|edge|e)(?![a-z0-9]))*)")


def for_that_phone(rows: list, query: str) -> list:
    """"جراب s26": covers for the S26, not for the S26 Ultra (a title that lists several phones will do)."""
    read = lambda text: [(m.group(1), frozenset(re.findall(r"[a-z]+", m.group(2)))) for m in _MODEL.finditer(re.sub(r"(?<=\d)(?=(?:pro|ultra|plus|fe)(?![a-z]))", " ", _latin(text)))]
    want = [w for w in read(query) if not re.search(rf"{w[0]} ?(?:w|وات|واط|gb|جيجا|mah|مللي|متر|m(?![a-z]))", _latin(query))]
    if len(want) != 1:
        return rows
    return [r for r in rows if want[0] in read(r["title"] or "")] or rows
