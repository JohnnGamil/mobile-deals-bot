"""What fits a device: its screen protector, cover, lens protector, strap, charger, cable, spare screen or battery.

"اسكرينة a57" was answered with a cover, "شاحن a57" with nothing and "بطارية a57" with the phone itself: the words of the
search were looked for in the titles, and shops write these titles in every way ("شاشة حماية زجاج مقوى لـ Samsung A57 / A56").
Here the search and each title are read the same way: what the thing is, and the devices it fits. Only a title that is that
thing and names that very device is an answer (the S26 isn't the S26 Ultra). A charger, a cable or earphones fit any phone,
and shops don't write the phone on them: those are the maker's own. The answer says which of the two it is.
"""
from __future__ import annotations

import re
from typing import NamedTuple

_A, _Z = r"(?<![\u0621-\u064a])", r"(?![\u0621-\u064a])"
_a, _z = r"(?<![a-z])", r"(?![a-z])"
# what a title (or a search) says the thing is; at the same place the first in this list wins
_KINDS: dict[str, str] = {
    "powerbank": r"باور ?بان?ك|بور بانك|باور بنك|power ?bank",
    "lens": r"(?:غطاء|زجاج|حلقه|طقم)? ?(?:واقي|واقيه|حمايه|لحمايه|حامي|اسكرين\w*|سكرين\w*)(?: (?:زجاج\w*|معدني\w*))? ?(?:ل|ال|لل)?(?:عدس\w*|كاميرا)|"
            r"(?:عدس\w*|زجاج) (?:ال)?كاميرا|(?:lens(?:es)?|camera)(?: lens(?:es)?)? (?:screen )?(?:protector|protection|film|glass|cover|guard)",
    "screen": rf"{_A}(?:ال|ل|لل)?(?:اسكرين(?:ه|ات)?|سكرين(?:ه|ات)?)(?! ?(?:شوت|لاب)){_Z}|(?:واقي|واقيه|حامي|حمايه|لحمايه)(?: زجاج\w*)? (?:ال|ل|لل)?شاش\w*|"
              rf"شاش\w+ (?:ال)?حمايه|(?:زجاج|فيلم|طبقه|لاصقه?|لزقه|ستيكر) (?:ال)?(?:حمايه|شاشه)|زجاج (?:مقوي|مقسي|نانو)|"
              rf"screen ?(?:protector|guard|film|protection)|tempered(?: glass)?|glass protector|{_a}privacy glass|protective film",
    "cover": rf"{_A}(?:ال|ل|لل)?(?:جراب(?:ات)?|اجربه|كفر(?:ات)?|حافظ(?:ه|ات)|غطاء (?:خلفي|حمايه|واقي|للهاتف|للموبايل|هاتف|موبايل)|غطاء){_Z}|"
             rf"{_a}(?:cases?|covers?|bumper|folio|sleeve|origami){_z}",
    "strap": rf"{_A}(?:ال|ل|لل)?(?:استي?ك|سوار|اسوره|حزام|رباط){_Z}|{_a}(?:straps?|bracelet|band for|watch ?bands?|sport loop|sport band|milanese|wristband){_z}",
    "charger": rf"{_A}(?:ال|ل|لل)?(?:شاحن|شواحن|راس شحن|راس شاحن|قاعده شحن){_Z}|{_a}(?:chargers?|power adapter|charging (?:dock|station|pad)){_z}",
    "cable": rf"{_A}(?:ال|ل|لل)?(?:كابل(?:ات)?|كيبل|وصله|سلك){_Z}|{_a}cables?{_z}",
    "battery": rf"{_A}(?:ال|ل|لل)?بطاري(?:ه|ات){_Z}|{_a}batter(?:y|ies){_z}",
    "headphones": rf"{_A}(?:ال|ل|لل)?(?:سماعه|سماعات|هاند ?فري){_Z}|{_a}(?:earphones?|headphones?|earbuds|headsets?|handsfree){_z}",
    "lcd": rf"{_A}(?:شاشه|شاشات){_Z}|{_a}(?:lcd|display|screen replacement){_z}",
}
_KIND_RX = {k: re.compile(rx) for k, rx in _KINDS.items()}
# how to ask the names in memory for a kind's titles (parts of words will do)
_ANCHORS = {
    "lens": ("عدس", "كاميرا", "lens", "camera"), "screen": ("سكرين", "شاش", "زجاج", "حمايه", "screen", "tempered", "glass", "film"),
    "cover": ("جراب", "كفر", "حافظ", "غطاء", "case", "cover", "folio", "sleeve", "bumper", "origami"),
    "strap": ("استيك", "استك", "سوار", "اسوره", "حزام", "رباط", "strap", "band", "bracelet", "loop", "milanese"),
    "charger": ("شاحن", "شواحن", "شحن", "charg", "adapter"), "cable": ("كابل", "كيبل", "وصله", "سلك", "cable"),
    "battery": ("بطاري", "batter"), "headphones": ("سماع", "هاند", "phones", "buds", "headset"), "lcd": ("شاش", "lcd", "display", "screen"),
}
_NAMES = {"lens": "حماية كاميرا", "screen": "اسكرينة", "cover": "جراب", "strap": "استيك", "charger": "شاحن", "cable": "كابل",
          "battery": "بطارية", "headphones": "سماعة", "lcd": "شاشة بديلة"}
UNIVERSAL = {"charger", "cable", "headphones"}            # fit any phone: shops name no model on them
# phones need no lens protector's word for a camera; watches have no charger port either: which kinds go with which devices
_WEARABLE = {"watch", "band", "airpods", "buds", "ipad", "tab", "pad", "macbook"}

_BRAND_WORD = {"samsung": "samsung|galaxy", "apple": "apple|iphone|ipad|airpods|macbook|ابل", "xiaomi": "xiaomi|redmi|poco|mi",
               "oppo": "oppo|reno", "realme": "realme", "vivo": "vivo", "honor": "honor", "huawei": "huawei|nova|matepad|freebuds",
               "infinix": "infinix", "tecno": "tecno|camon|spark|pova", "nokia": "nokia", "motorola": "motorola|moto", "oneplus": "oneplus|one plus",
               "google": "google|pixel", "itel": "itel", "nothing": "nothing", "lenovo": "lenovo|لينوفو", "amazfit": "amazfit|امازفيت",
               "garmin": "garmin|جارمن", "anker": "anker|soundcore|انكر", "jbl": "jbl", "sony": "sony|playstation|سوني"}
_BRAND_RX = {b: re.compile(rf"(?<![a-z\u0621-\u064a])(?:{w})(?![a-z\u0621-\u064a])") for b, w in _BRAND_WORD.items()}
_AR_BRAND = {"samsung": "سامسونج", "apple": "ايفون", "xiaomi": "شاومي", "oppo": "اوبو", "realme": "ريلمي", "vivo": "فيفو", "honor": "هونر",
             "huawei": "هواوي", "infinix": "انفينكس", "tecno": "تكنو"}

# a range of a maker: the number after it means nothing without it ("reno 15" isn't the "note 15")
_LINES = ("iphone", "ipad", "airpods", "buds", "watch", "band", "tab", "matepad", "pad", "macbook", "note", "redmi", "poco", "reno", "find", "nova", "magic",
          "hot", "smart", "spark", "camon", "pova", "pop", "edge", "pixel", "gt", "mate", "pura", "nord", "fold", "flip", "play", "narzo", "zero",
          "choice", "y", "p")
_MAKERS = ("galaxy", "samsung", "xiaomi", "mi", "realme", "honor", "oppo", "vivo", "huawei", "infinix", "tecno", "oneplus", "google", "itel", "nokia",
           "motorola", "moto", "apple", "amazfit", "garmin", "lenovo")
_SAME_LINE = {"galaxy": "samsung", "mi": "xiaomi", "moto": "motorola"}
_VERS = r"(?:pro|max|plus|ultra|fe|lite|mini|air|se|neo|turbo|fusion|slim|classic|active|edge(?! ?\d)|fit|xl|kids)(?![a-z0-9])"
_UNIT = r"(?:mah|gb|tb|mm|cm|inch|kg|ml|hz|pcs|in|w|m|h|g|v|a|d|k|x|l|مم|ملم|سم|وات|واط|بوصه|انش|جيجا|قطع|قطعه|امبير|مللي|متر|درجه|هرتز|فولت|لتر|شعله|%|في)"
_CORE = rf"(?:[a-z]{{0,2}}\d{{1,3}}[a-z]{{0,2}})(?![a-z0-9]|\.\d)"
_LINE_RX = "|".join(sorted(_LINES + _MAKERS, key=len, reverse=True))
_TOKEN = re.compile(rf"(?<![a-z0-9.])(?:(?P<line>{_LINE_RX})(?![a-z])[\s\-]*)?(?P<before>(?:{_VERS}[\s\-]*)*)"
                    rf"(?P<core>(?:(?<=iphone )(?:xs|xr|x|se|air|duo)(?![a-z0-9])|{_CORE}))(?P<after>(?:[\s\-]*{_VERS})*)")
_NAKED = re.compile(rf"{_a}(?P<line>{'|'.join(x for x in _LINES if len(x) > 2)})(?P<vers>(?:[\s\-]*{_VERS})*)(?![a-z0-9])(?![\s\-]*(?:{_CORE}))")
_JOIN = re.compile(r"[\s\-]*(?:\(?\s*(?:5g|4g|lte|\d{4}|\d\.\d\"?|inch|سم|بوصه)\s*\)?[\s\-]*)*(?:/|,|،|&|\||\+|(?<![\u0621-\u064a])(?:و|او|and|or)(?![\u0621-\u064a])|-|plus)?\s*")
_MORE = re.compile(rf"\s*[/&]\s*((?:{_VERS}\s*)+)(?!\s*\d)")
_MEASURE = re.compile(rf"\s*-?\s*{_UNIT}(?![a-z\u0621-\u064a])")
_BIG = re.compile(r"\d")


class Device(NamedTuple):
    line: str                # "iphone", "note", "" when the title gives none
    core: str                # "17", "s26", "x9d", "" ("جراب ايربودز")
    versions: frozenset


class Wanted(NamedTuple):
    kind: str
    device: Device
    brands: frozenset        # makers it may be of
    net: str
    words: str               # what else was typed: a colour, a maker of covers
    phone: bool


def _latin(text: str) -> str:
    from .exact import _latin as latin
    from .catalog import normalize_text
    t = re.sub(r"[()\[\]{}«»\"'‘’“”:؛;*®™]", " ", normalize_text(text))
    t = re.sub(r"(?<![\u0621-\u064a])ل(?:ـ+)? ?(?=[a-z0-9])", " ", t.replace("ـ", ""))                  # "لـ Samsung", "ل a57"
    t = re.sub(r"(?<![\u0621-\u064a])(?:ل|لل|ال|لا)(?=ايفون|يفون|جالاكس|جالكس|سامسونج|شاومي|ريدمي|اوبو|وبو|هونر|هواوي|ريلمي|فيفو|انفينكس|تكنو|ايباد|ابل|رينو|نوت)", " ", t)
    t = re.sub(r"(?<![\u0621-\u064a])يفون", "ايفون", t)
    t = re.sub(r"(?<![\u0621-\u064a])(?:سامسونج|سامسونغ|سمسونج)(?![\u0621-\u064a])", " samsung ", t)
    t = re.sub(r"(?:في ال|بال|/ ?|\d ?|ملي? |امبير )ساع(?:ه|ات)(?![\u0621-\u064a])", " ", t)                   # "20000 مللي امبير في الساعه"
    t = latin(t)
    t = re.sub(r"iphone (?:اكس|x) ?(?:اس|s)(?![\u0621-\u064aa-z])", "iphone xs", t)
    t = re.sub(r"iphone (?:اكس|x) ?(?:ار|r)(?![\u0621-\u064aa-z])", "iphone xr", t)
    t = re.sub(r"iphone اكس(?![\u0621-\u064a])", "iphone x", t)
    t = re.sub(r"(?<![a-z])pro ?max(?![a-z])|promax", "pro max", t)
    t = re.sub(r"(?<![a-z])(xs) ?max", r"\1 max", t)
    t = re.sub(r"(?<![a-z])(?:series|gen(?:eration)?|smart ?(?=watch|band)|الجيل|الاصدار|اصدار|سلسله|فئه|i(?=watch)|i- (?=watch))(?![a-z\u0621-\u064a])", " ", t)
    t = re.sub(r"(?<=[a-z0-9])(?=[\u0621-\u064a])|(?<=[\u0621-\u064a])(?=[a-z0-9])", " ", t)
    t = re.sub(r"(?<![a-z0-9])([asmfzxy]) (?=\d{1,3}(?![\d.]))", r"\1", t)                                # "a 57"
    return " ".join(t.split())


def devices(text: str) -> list[Device]:
    """Every device a title (already in Latin letters) says it fits: "iphone 15/15 plus & 14" -> the 15, the 15 Plus, the 14."""
    out, last, end = [], "", -99
    for m in _TOKEN.finditer(text):
        core, line = m.group("core"), m.group("line") or ""
        follows = end >= 0 and _JOIN.fullmatch(text[end:m.start()]) is not None
        if core[-1].isdigit() and _MEASURE.match(text, m.end("core")) and not m.group("after") and not core[0].isalpha() or \
                re.fullmatch(rf"\d+{_UNIT}", core) and not (line and core[-1] in "adkx") or core in ("5g", "4g", "3d", "2d"):
            continue                                       # "45w", "6 قطع", "44mm"
        line = _SAME_LINE.get(line, line)
        if not line:
            line = last if follows else ""
        vers = frozenset(re.findall(r"[a-z]+", m.group("before") + " " + m.group("after")))
        out.append(Device(line, core, vers))
        last, end = line, m.end()
        if more := _MORE.match(text, m.end()):                    # "14 pro / pro max"
            out.append(Device(line, core, frozenset(more.group(1).split())))
            end = more.end()
    for m in _NAKED.finditer(text):
        out.append(Device(m.group("line"), "", frozenset(re.findall(r"[a-z]+", m.group("vers")))))
    return out


def kinds_in(text: str) -> list[str]:
    """What a normalised title is, the first thing it says first, then what comes with it."""
    at = {}
    for i, (k, rx) in enumerate(_KIND_RX.items()):
        if m := rx.search(text):
            start = m.start() + len(m.group(0)) - len(m.group(0).lstrip())
            at[k] = (start, i)
    # a lens cover isn't a cover, a screen protector isn't a screen: the longer name at the same place
    return sorted(at, key=lambda k: at[k])


# "جراب لابتوب", "اسكرينة تابلت": any of them
_ANY = {"tablet": rf"{_a}(?:tablet|ipad|tab|matepad|pad){_z}|تابلت|جهاز لوحي", "laptop": rf"{_a}(?:laptop|macbook){_z}|لاب ?توب|كمبيوتر محمول"}
_BUNDLE = re.compile(r"^\W*(?:\w+ ){0,3}(?:مجموعه|طقم|باقه|بندل|bundle|kit|set|حمايه كامله)(?![\u0621-\u064aa-z])|\d ?(?:في|in) ?1")


def _makers(text: str) -> frozenset:
    return frozenset(b for b, rx in _BRAND_RX.items() if rx.search(text))


_FILLER = re.compile(rf"{_A}(?:ل|لل|لـ|من|بتاع\w*|موبايل|تليفون|تلفون|هاتف|جهاز|فون|لموبايل|لهاتف|لتليفون|عايز|عاوز|سعر|اسعار|بكام|كام|ارخص|احسن|افضل|اصلي\w*|اوريجينال|زجاج|"
                     rf"حمايه|شاشه|الشاشه|شحن|سريع|تغيير|بديله|بديل|جديد\w*|الجيل|جيجا|ساعه){_Z}|"
                     rf"{_a}(?:for|the|phone|mobile|original|fast|galaxy|glass|tempered|screen|gb|new|smart|type|5g|4g){_z}")
_SPARE = re.compile(r"بديل|تغيير|lcd|oled|amoled|انسيل|incell|replacement|digitizer|اوريجينال|قطع غيار|شاشه لمس")


# after a maker's name alone these are a TV's inches ("شاشة سامسونج 55") and a charger's watts ("شاحن سامسونج 25"), not a phone
_INCHES = {str(n) for n in (19, 20, 21, 22, 23, 24, 25, 27, 28, 29, 30, 32, 34, 38, 39, 40, 42, 43, 45, 48, 49, 50, 55, 58, 60, 65, 70, 75, 77, 82, 83, 85,
                            86, 98, 100, 115)}
_WATTS = {str(n) for n in (5, 10, 12, 15, 18, 20, 22, 25, 30, 33, 35, 44, 45, 50, 60, 65, 66, 67, 68, 80, 90, 100, 120, 125, 140)}
_INCH = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d)?) ?(?:بوصه|انش|inch(?:es)?)(?![a-z\u0621-\u064a])|(?<![\d.])(1[1357]\.[36])(?!\d)")


def _a_measure(kind: str, d: Device) -> bool:
    return d.line in _MAKERS and not d.versions and d.core in (_INCHES if kind == "lcd" else _WATTS if kind in UNIVERSAL else ())


def wanted(query: str, db=None) -> Wanted | None:
    """"اسكرينة a57" -> a screen protector for the Samsung A57. None: no add-on, or nothing that says for which device."""
    from .catalog import normalize_text
    q = " ".join(normalize_text(query).split())
    kinds = [k for k in kinds_in(q)]
    if not kinds:
        return None
    kind = kinds[0]
    if kind == "powerbank" or kind == "lcd" and not re.match(r"(?:ال)?شاشه |lcd |.* (?:lcd|display|screen replacement)$", q):
        return None
    rest = q
    for k in kinds:                                        # "جراب واسكرينة s26"
        rest = _KIND_RX[k].sub(" ", rest)
    text = _latin(rest)
    net = re.search(r"(?<![a-z0-9])([45])g(?![a-z0-9])", text)
    text = re.sub(r"(?<![a-z0-9])[45]g(?![a-z0-9])", " ", text)
    found = [d for d in devices(text) if d.line or re.search(r"[a-z]\d", d.core) or d.versions and d.core]
    if found and all(_a_measure(kind, d) for d in found):
        return None
    if kind in ("cover", "screen") and not any(d.core for d in found) and (size := _INCH.search(q)):      # "جراب لينوفو 15.6": a laptop's
        found, text = [], text + (" laptop" if float(size.group(1) or size.group(2)) >= 13 else " tablet")
    phone = None
    if db is not None and not any(d.line in _WEARABLE for d in found):
        phone = db._read_phone(rest)
    if not found and kind in ("screen", "cover") and (any_of := next((k for k, w in (("tablet", "tablet|تابلت"), ("laptop", "laptop|لاب ?توب")) if re.search(w, text)), None)):
        left = re.sub(r"tablet|\w*تابلت|laptop|\w*لاب ?توب", " ", _FILLER.sub(" ", text))
        if _INCH.search(q):                                # one that size fits any maker's
            left = re.sub(rf"{_a}(?:{'|'.join(_BRAND_WORD.values())}){_z}|بوصه|انش", " ", left)
        return Wanted(kind, Device(any_of, "", frozenset()), frozenset(), "", " ".join(left.split()), False)
    if not found:
        makers = _makers(text)                             # "اسكرينة سامسونج"
        if len(makers) != 1 or kind not in ("screen", "lens", "cover", "lcd") or kind == "lcd":
            return None
        found = [Device(next(iter(makers)), "", frozenset())]
    best = max(found, key=lambda d: (bool(d.core), bool(d.line), len(d.versions)))
    makers = _makers(text)
    if phone and not makers:
        makers = frozenset(b for b, _ in phone.phones)
    line = best.line
    if not line and best.core.isdigit() or not makers and line == "iphone":        # "جراب 17 برو": the iPhone, as everywhere else
        line, makers = line or "iphone", makers or frozenset({"apple"})
    if best.core and not makers and not line:
        if re.fullmatch(r"[asmfz]\d{2}[a-z]?", best.core):
            makers = frozenset({"samsung"})
        elif kind not in ("screen", "cover", "lens"):
            return None                                    # "كابل cat6", "بطارية cr2032": not a device we know
    if kind == "lcd" and (line in _WEARABLE or not best.core):
        return None
    left = _TOKEN.sub(" ", text, count=0) if best.core else _NAKED.sub(" ", text)
    left = re.sub(rf"{_a}(?:{_LINE_RX}|{'|'.join(_BRAND_WORD.values())}){_z}", " ", left)
    left = re.sub(r"(?<!\d)(?:32|64|128|256|512|1024|\d{1,2} ?(?:mm|مم|ملم))(?!\d)", " ", _FILLER.sub(" ", left))
    left = " ".join(w for w in left.split() if len(w) > 1)
    return Wanted(kind, Device(line, best.core, best.versions), makers, net.group(1) + "g" if net else "", left,
                  line not in _WEARABLE)


def _same(want: Wanted, d: Device) -> bool:
    w = want.device
    if not w.core:
        return (d.line == w.line or w.line in _MAKERS) and (not w.versions or w.versions <= d.versions)
    if w.core != d.core or w.versions != d.versions:
        return False
    if w.line in ("watch", "band") and not d.line:
        return True                                        # "apple watch 49mm ultra 2 se series 10 9 8 7": lists them bare
    if d.line == w.line or w.line in _SAME_LINE and _SAME_LINE[w.line] == d.line:
        return True
    lettered = bool(re.match(r"[a-z]+\d", w.core))           # "s26" says it all; "15" needs its "reno"
    ranges = {x for x in (w.line, d.line) if x and x not in _MAKERS}
    if lettered:
        return len(ranges) < 2 or ranges == {"redmi", "poco"}
    return not ranges and (not w.line or not d.line) and bool(want.brands)


def makers_of_phone(text: str) -> bool:
    return bool(_makers(text) & set(_AR_BRAND)) and "ipad" not in text


def fits(want: Wanted, title: str, text: str | None = None) -> bool:
    """Does the title name the very device?"""
    text = text or _latin(title)
    if want.device.line in _ANY:
        return re.search(_ANY[want.device.line], text) is not None and not re.search(r"لوحه (?:ال)?مفاتيح|للوحه|keyboard|كادي|caddy|هارد|لصق|طاوله", text)
    if w := want.brands:
        makers = _makers(text)
        if makers and not makers & w or not makers and want.device.line in _MAKERS and want.device.core.isdigit():
            return False                                   # "جراب هونر 400": not the lid of a 400 ml bottle
    if not want.device.core and want.device.line in _MAKERS and not want.device.versions:
        return bool(_makers(text) & want.brands) and not (want.brands & set(_AR_BRAND)) or bool(_makers(text) & want.brands) and not re.search(
            rf"{_a}(?:watch|band|buds|tab|pad|ipad|airpods|macbook|laptop){_z}|سماع|لاب ?توب|شاشه تلفزيون|تلفزيون", text)
    size = want.device.line in ("watch", "ipad") and want.device.core.isdigit() and int(want.device.core) >= 38
    if size:                                               # "استيك ابل واتش 44": the size, not the 44th of its line
        return want.device.line in text and re.search(rf"(?<![\d.]){want.device.core}(?!\d)", text) is not None
    if want.device.line in ("watch", "band") and want.device.line not in text:
        return False
    mine = [d for d in devices(text) if _same(want, d)]
    if not mine and want.device.line == "watch" and want.device.core.isdigit() and not want.device.versions:       # "series 1-10"
        mine = [1 for m in re.finditer(r"(?<![\d.])(\d) ?(?:-|الي|to) ?(\d{1,2})(?![\d.])", text) if int(m.group(1)) <= int(want.device.core) <= int(m.group(2)) <= 12]
    if not mine:
        return False
    if want.phone and re.search(rf"{want.device.core}[\s\-]*inch|لاب ?توب|{_a}(?:laptop|ipad){_z}", text) and not makers_of_phone(text):
        return False
    if want.net and want.device.core:                      # a cover for the 4G one doesn't fit the 5G one
        said = set(re.findall(r"(?<![a-z0-9])([45]g)(?![a-z0-9])", text))
        return not said or want.net in said
    return True


def _of_kind(want: Wanted, r) -> int:
    """2: that thing; 1: comes with it (a cover with a screen protector); 0: neither."""
    kinds = kinds_in(r["norm"])
    if not kinds:
        return 0
    if want.kind == "lcd":
        return 2 if kinds[0] == "lcd" and "screen" not in kinds and "cover" not in kinds and _SPARE.search(r["norm"]) else 0
    if want.kind == "battery":
        return 2 if kinds[0] == "battery" and _KIND_RX["battery"].search(r["norm"]).start() < 25 and not re.search(r"مغناطيسيه|magnetic|magsafe|باور ?كور|شاحن لاسلكي", r["norm"]) else 0
    kinds = [k for k in kinds if k != "lcd"]               # "شاشه حمايه ...", "Display protection ..."
    if not kinds or want.kind not in kinds:
        return 0
    if "powerbank" in kinds:
        return 0
    if want.kind == "screen" and kinds[0] == "lens" and not re.search(r"screen protector|شاشه|سكرين", r["norm"]):
        return 0                                           # the camera's glass
    if want.kind == "screen" and re.search(r"(?:عدسه|عدسات) (?:ال)?كاميرا|camera lens", r["norm"]) and not re.search(r"شاش|سكرين|screen", r["norm"]):
        return 0
    if _BUNDLE.search(r["norm"]) and len(kinds) > 1:
        return 1
    if want.kind == "charger" and re.search(r"ساعه|(?<![a-z])watch|سياره|(?<![a-z])car(?![a-z])|لاب ?توب|laptop|سماع|airpods|3500|بطاريات|لعبه|مشترك|محول كهرباء|فيشه مصر", r["norm"]) and want.phone:
        return 0
    if want.kind == "headphones" and re.search(r"محول|adapter|splitter|جراب|كفر|حامل", r["norm"]) or \
            want.kind == "strap" and re.match(r"\W*(?:ساعه|ساعات) (?:يد|رجالي|حريمي|نسائيه|رقميه|كوارتز|اطفال)", r["norm"]):
        return 0
    if want.kind == "cable" and re.search(r"display ?port|hdmi|(?<![a-z])aux(?![a-z])|انبوب|انكماش|ينكمش|منظم|حامل|علبه|حمايه (?:ال|ل|لل)?كابل|واقي (?:ال|ل|لل)?كابل|organizer|protector", r["norm"]):
        return 0
    if kinds[0] == want.kind:
        return 2
    # "Apple Watch 42mm Case with Glass", "UNIQ ... IPHONE 18 FILM CASE FRIENDLY": what an English title ends with
    if want.kind == "screen" and kinds[0] == "lens" and re.search(r"screen protector", r["norm"]) or \
            want.kind == "strap" and kinds[0] == "cover" and re.match(r"\W*(?:\w+ ){0,4}(?:strap|band)", r["norm"]):
        return 2
    return 1


def _itself(want: Wanted, r) -> bool:
    """The watch, the tablet or the earbuds themselves ("Apple Watch ... Aluminium Case with Sport Band")."""
    from .exact import Thing, is_it
    if want.device.line not in _WEARABLE:
        return False
    if re.search(r"(?:alumin\w*|titanium|steel|gold|black|silver|midnight|starlight|graphite) case|(?:charging|شحن) case|علبه شحن|gps|cellular", r["norm"]) and \
            not re.search(r"compatible|متوافق|(?<![a-z])for(?![a-z])", r["norm"]):
        return True
    line = "pad" if want.device.line == "matepad" else want.device.line
    return r["last_price"] > 1500 and is_it(Thing(line, "", frozenset()), r["title"], r["brand"])


def _find(db, want: Wanted, max_age: int) -> tuple[list, list, list]:
    """(what was asked for, the same without the other words typed, what comes with one)."""
    from .catalog import matches, query_terms
    digits = re.sub(r"\D", "", want.device.core)
    rows = db.both(_ANCHORS[want.kind], [digits] if digits else _line_words(want), max_age)
    exact, with_it = [], []
    for r in rows:
        if r["category"] == "mobiles":
            continue
        sort = _of_kind(want, r)
        if sort and fits(want, r["title"]) and not _itself(want, r):
            (exact if sort == 2 else with_it).append(r)
    if want.words:
        terms = query_terms(want.words)
        return [r for r in exact if matches(r["title"], terms, r["norm"])], exact, with_it
    return exact, exact, with_it


def _line_words(want: Wanted) -> tuple[str, ...]:
    from .exact import _SPELLED
    line = want.device.line
    if line in _ANY:
        return {"tablet": ("tablet", "تابلت", "ipad", "ايباد", "اي باد", "tab", "pad", "لوحي"), "laptop": ("laptop", "لاب", "macbook", "ماك", "محمول")}[line]
    if line in _SPELLED:
        return _SPELLED[line]
    words = {"iphone": ("iphone", "يفون"), "samsung": ("samsung", "سامسون", "galaxy", "جالاكس", "جالكس")}
    if line in words:
        return words[line]
    from .spellings import GROUPS, _WHERE
    i = _WHERE.get(line)
    return tuple(n.split("&")[0] for n in GROUPS[i][0]) if i is not None else (line,)


def search(db, query: str, max_age: int) -> list | None:
    """The offers for "اسكرينة a57" and its like. None: no add-on for a device was asked, search the words. []: nobody sells one."""
    want = wanted(query, db)
    if want is None:
        return None
    exact, loose, with_it = _find(db, want, max_age)
    if want.kind in UNIVERSAL and want.phone:
        own = _makers_own(db, want, max_age)
        have = {r["key"] for r in exact}
        both = (exact or loose) + [r for r in own if r["key"] not in have]
        return both or None
    if exact or loose:
        return exact or loose
    if want.kind == "strap" and (want.device.core or want.device.versions):      # its maker's, when none names that one (note)
        return _find(db, want._replace(device=Device(want.device.line, "", frozenset()), words=""), max_age)[0]
    if want.device.line in _ANY or want.kind in UNIVERSAL and not (want.device.line in _WEARABLE) or want.kind == "cover" and not want.device.core and not want.device.versions:
        return None                                        # "جراب ايفون": the words will do
    return with_it if want.kind in ("screen", "lens", "cover") else []


def _makers_own(db, want: Wanted, max_age: int) -> list:
    """The maker's own chargers, cables or earphones; for the iPhone, the ones that say they are for it."""
    brand = next((_AR_BRAND[b] for b in sorted(want.brands) if b in _AR_BRAND), None)
    if not brand:
        return []
    maker = Wanted(want.kind, Device(next(iter(want.brands)) if brand != "ايفون" else "iphone", "", frozenset()), want.brands, "", "", True)
    rows = [r for r in db.both(_ANCHORS[want.kind], _line_words(maker), max_age)
            if r["category"] != "mobiles" and _of_kind(maker, r) == 2 and _makers(_latin(r["title"])) & want.brands]
    if want.kind == "headphones":
        rows = [r for r in rows if not re.search(r"جراب|كفر|حامل|(?<![a-z])(?:case|cover|stand)(?![a-z])", r["norm"])]
    return rows


def note(query: str, rows, db=None) -> str:
    """The line that says the answer isn't quite what was asked ("" when it is)."""
    want = wanted(query, db)
    if want is None or not (want.device.core or want.device.versions) or not rows:
        return ""
    name = _NAMES[want.kind]
    if any(_of_kind(want, r) == 2 and fits(want, r["title"]) for r in rows[:1]):
        from .catalog import matches, query_terms
        if want.words and not matches(rows[0]["title"], query_terms(want.words), rows[0]["norm"]):
            return "⚠️ مش لاقيه بنفس المواصفات اللي كتبتها. الموجود لنفس الجهاز:\n\n"
        return ""
    if want.kind in UNIVERSAL:
        return {"charger": "ℹ️ المتاجر مابتكتبش الموبايل على الشاحن. دي الشواحن اللي من نفس الشركة أو ليها، اتأكد من شكل الفيشة:\n\n",
                "cable": "ℹ️ المتاجر مابتكتبش الموبايل على الكابل. دي الكابلات اللي من نفس الشركة أو ليها، اتأكد من شكل الفيشة:\n\n",
                "headphones": "ℹ️ السماعات بتركب على أي موبايل. دي اللي من نفس الشركة:\n\n"}[want.kind]
    if want.kind == "strap":
        return "⚠️ مش لاقي استيك مكتوب عليه الموديل ده. دي استيكات لنفس النوع، اتأكد من المقاس:\n\n"
    if any(_of_kind(want, r) for r in rows[:1]):
        return f"⚠️ مش لاقي {name} لوحدها للجهاز ده دلوقتي. الموجود طقم فيه {name} مع حاجات تانية:\n\n" if want.kind != "cover" else \
            f"⚠️ مش لاقي {name} لوحده للجهاز ده دلوقتي. الموجود طقم فيه {name} مع حاجات تانية:\n\n"
    return ""


def nobody(query: str, db) -> str:
    """The answer when no shop has one: what it was read as, and what there is for that device instead."""
    want = wanted(query, db)
    if want is None:
        return ""
    others = []
    if not want.device.core and not want.device.versions:
        return f"مش لاقي {_NAMES[want.kind]} للنوع ده في أي متجر دلوقتي 🤔"
    for kind in ("cover", "screen", "lens"):
        if kind != want.kind and (rows := _find(db, want._replace(kind=kind, words=""), 3 * 86400)[0]):
            low = min(rows, key=lambda r: r["last_price"])
            others.append(f"{_NAMES[kind]} من <b>{low['last_price']:,.0f} ج.م</b>")
    return f"مش لاقي {_NAMES[want.kind]} للجهاز ده في أي متجر دلوقتي 🤔" + (f"\nالموجود ليه: {'، '.join(others)}" if others else "")
