"""Checks that make a deal trustworthy.

1. Cross-store check: the same phone (brand + model + storage) on the other
   stores. A store's "was 60,000, now 31,010 (-48%)" means nothing if the same
   phone sells for 31,000 everywhere; it means a lot if others sell it for 38,000.
2. Tax status: Egypt charges customs on imported phones, so whether a listing is
   "مدفوع الضريبة" matters. Stores rarely say it, so we only report what the
   listing actually states, and say "not stated" otherwise.
"""
from __future__ import annotations

import re
import time

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

_SERIES = re.compile(
    r"\b(redmi note|note|smart|hot|spark\s*go|spark|camon|pop|zero|nord|reno|find x|magic|nova|edge|pixel|redmi|poco|play|"
    r"narzo|mate|pura|fold|flip|honor|oppo|vivo|realme|tecno|xiaomi|gt)\s*"
    # the number is the model's, not "OPPO 4G", "ريلمي 256 جيجا" or "Edge 8/256" (RAM/storage)
    r"(\d{1,3}(?!g\b)[a-z]?)\b(?!\s*(?:gb|جيجا|[/+]\s*\d))")
_IPHONE = re.compile(r"(?:iphone|ايفون|آيفون)\s*(\d{1,2})(?!\d)\s*(pro max|pro|plus|air|mini|e)?")
_MODEL = re.compile(r"\b([a-z]{1,2}\d{1,3}[a-z]{0,2})\b")
_NOT_MODEL = re.compile(r"^(\d|[45]g$|gb$|mah$|hz$|ip\d|usb|nfc|lte|sim|esim)")
_STORAGE = re.compile(r"(\d{2,4})\s*(?:gb|g\b|جيجا|جيجابايت|جيجا بايت)")
_TB = re.compile(r"(?<![\d.])([12])\s*-?\s*(?:tb|t\b|تيرا)")
_RAM_SLASH = re.compile(r"\b\d{1,2}\s*(?:gb\s*)?(?:[/+]\s*(\d{2,4})|[*x-]\s*(64|128|256|512))\b")
_STORAGE_SLASH = re.compile(r"\b(\d{2,4})\s*/\s*\d{1,2}\b")   # '256/8' (storage/RAM)
_STORAGE_WORD = re.compile(r"(?:تخزين|storage|rom)[^\d،,/]{0,12}(32|64|128|256|512)(?!\d)")
_STORAGE_SIZES = {32, 64, 128, 256, 512, 1024, 2048}

TAX_PAID = re.compile(r"مدفوع(?:ة)?\s*ال?ضريب|ضريبة مدفوعة|الضرائب المدفوعة|ضرائب مدفوعة|tax[\s-]*paid|customs[\s-]*paid|مدفوع الجمارك", re.I)
TAX_UNPAID = re.compile(r"غير مدفوع|بدون ضريب|نسخة دولية|إصدار دولي|نسخة صينية|إصدار صيني|إصدار جلوبال|نسخة جلوبال|international version|global version|not tax", re.I)
# the same name in Arabic listings
_AR_WORDS = [("آي فون", "iphone"), ("اي فون", "iphone"), ("أي فون", "iphone"), ("جي تي", " gt "), ("فولد", " fold "),
             ("فليب", " flip "), ("برو ماكس", " pro max"), ("بروماكس", " pro max"), ("برو", " pro"), ("بلس", " plus"), ("الترا", " ultra"),
             ("ألترا", " ultra"), ("أولترا", " ultra"), ("لايت", " lite"), ("ماكس", " max"), ("نيو", " neo"),
             ("ريدمي", "redmi"), ("نوت", "note"), ("رينو", "reno"), ("نوفا", "nova"), ("سبارك", "spark"),
             ("كامون", "camon"), ("هوت", "hot"), ("سمارت", "smart"), ("بوكو", "poco"), ("ماجيك", "magic"),
             ("ميت", "mate"), ("بورا", "pura"), ("ايفون", "iphone"), ("آيفون", "iphone"), ("أيفون", "iphone"),
             ("اف اي", " fe"), ("هونر", "honor"), ("اوبو", "oppo"), ("أوبو", "oppo"), ("فيفو", "vivo"),
             ("ريلمي", "realme"), ("تكنو", "tecno"), ("بيكسل", "pixel"), ("بكسل", "pixel"), ("بلاي", "play"),
             ("نورد", "nord"), ("الجيل الخامس", " 5g "), ("إنفينيكس", "infinix"), ("انفينيكس", "infinix"),
             ("انفنيكس", "infinix"), ("انفينكس", "infinix"), ("انفنكس", "infinix"), ("جالاكسي", "galaxy "),
             ("جالكسي", "galaxy "), ("جالاكسى", "galaxy "), ("شاومي", "xiaomi"), ("هواوي", "huawei"), ("هواوى", "huawei")]
# short Arabic words, only as whole words ("جو" is in "جوال")
_AR_WHOLE = [("جو", "go"), ("ايدج", "edge"), ("إيدج", "edge"), ("اير", "air"), ("إير", "air"), ("زد", "z"), ("فايند", "find"), ("سليم", "slim"), ("بوفا", "pova"), ("بوب", "pop"), ("اونر", "honor"),
             ("أونر", "honor")]
# a model letter said in Arabic before its number: "إس 26" = S26, "اي 57" = A57
_AR_LETTER = re.compile(r"(?<![\u0600-\u06ff])(إس|اس|ايه|اي|إي|ام|إم|اكس|إكس|واي)\s*(?=\d)")
_AR_LETTERS = {"إس": "s", "اس": "s", "ايه": "a", "اي": "a", "إي": "a", "ام": "m", "إم": "m", "اكس": "x", "إكس": "x",
               "واي": "y"}
# and the letter after it: "رينو 8 تي" = Reno 8T, "نوفا 16 إس" = Nova 16S, "ايفون 17 اي" = 17e ("17 اي سيم" is an eSIM)
_AR_AFTER = re.compile(r"(\d) ?(?:(اف|إف|سي|تي|دي)|(اس|إس|اي|إي)(?! ?(?:سيم|\d{1,2}(?![\dg])|اي(?![\u0600-\u06ff]))))(?![\u0600-\u06ff])")
_AR_AFTERS = {"اف": "f", "إف": "f", "سي": "c", "تي": "t", "اس": "s", "إس": "s", "دي": "d", "اي": "e", "إي": "e"}
_NEW_VARIANT = r"pro ?max|pro|plus|ultra|fe|lite|max"
_BRAND_IN_TITLE = [("samsung", "samsung"), ("galaxy", "samsung"), ("iphone", "apple"), ("xiaomi", "xiaomi"),
                   ("redmi", "xiaomi"), ("poco", "xiaomi"), ("infinix", "infinix"), ("tecno", "tecno"), ("oppo", "oppo"),
                   ("realme", "realme"), ("honor", "honor"), ("vivo", "vivo"), ("huawei", "huawei"), ("nokia", "nokia"),
                   ("motorola", "motorola"), ("pixel", "google"), ("itel", "itel")]
_FIVE_G = re.compile(r"(?<![a-z0-9])5g(?![a-z0-9])")
# what follows the model number and changes the phone (and its price)
_VARIANT = re.compile(r"^[\s\-]*(pro\s*xl|pro\s*fold|pro\s*max|pro\s*\+|pro\s+plus|pro|ultra|plus|\+|fe\b|lite\b|neo\b|"
                      r"prime\b|max|mini|fusion|turbo|se\b|xl\b|s\b|i\b)")


def _ascii_names(t: str) -> str:
    for a, b in _AR_WORDS:
        t = t.replace(a, b)
    for a, b in _AR_WHOLE:
        t = re.sub(rf"(?<![\u0600-\u06ff]){a}(?![\u0600-\u06ff])", f" {b} ", t)
    t = _AR_LETTER.sub(lambda m: " " + _AR_LETTERS[m.group(1)], t)
    t = re.sub(r"galaxy\s*([a-z]\d)", r"galaxy \1", t)          # "جالكسيA27"
    t = re.sub(r" {2,}", " ", t)                               # "find  x10"
    t = re.sub(r"vivo في (?=\d)", "vivo v", t)
    t = _AR_AFTER.sub(lambda m: m.group(1) + _AR_AFTERS[m.group(2) or m.group(3)], t)        # "رينو 15 اف" = Reno 15F
    return re.sub(rf"(\d[a-z]?)({_NEW_VARIANT})(?![a-z])", r"\1 \2", t)         # "C85Pro", "S26Ultra", "17ProMax"


_NOT_A_PHONE = re.compile(r"\b(ezviz|imou|tp-link|tapo)\b|كاميرا (?:مراقبة|المراقبة|.{0,20}اللاسلكية)", re.I)
_BRAND_SPELLING = {"infinx": "infinix", "infinx mobile": "infinix", "redmi": "xiaomi", "poco": "xiaomi"}


def one_version(brand: str, model: str) -> bool:
    """A phone that isn't sold both as a 4G and as a 5G: its key never says which."""
    return brand in ("apple", "google") or model.startswith(("fold", "flip", "pixel", "iphone")) or \
        (brand == "samsung" and not re.match(r"(a[01]\d|m[01]\d|f[01]\d)(?!\d)", model))   # Samsung: only A0x/A1x/M1x/F1x have 4G+5G


def model_key(brand: str | None, title: str) -> str | None:
    """'Samsung جالاكسي A37 ... 256 جيجابايت' -> 'samsung|a37|256', 'S26 FE' -> 's26fe'."""
    if _NOT_A_PHONE.search(title):
        return None
    if not brand:                                      # Raya, Amazon and 2B often name the brand in the title only
        # only near the start, and not "for iPhone 17" (a case or an SSD that fits it): "لايفون", "for iphone"
        low = _ascii_names(" ".join(title.lower().split()[:5]))
        brand = next((b for w, b in _BRAND_IN_TITLE
                      if re.search(rf"(?<![a-zل])(?<!for ){w}(?![a-z])", low)), None)
        if not brand:                                  # a series only one brand makes: "موبايل سمارت 20"
            full = _ascii_names(title.lower().translate(_ARABIC_DIGITS))
            series = re.search(r"\b(smart|hot|spark|camon|pova|reno|find x|nova|pura|narzo)\s*\d", full)
            brand = {"smart": "infinix", "hot": "infinix", "reno": "oppo", "find x": "oppo", "nova": "huawei", "pura": "huawei",
                     "narzo": "realme"}.get(series.group(1), "tecno") if series else None
        if not brand:
            return None
    brand = _BRAND_SPELLING.get(brand.lower().strip(), brand)
    t = re.sub(r"[\u200e\u200f\u2066-\u2069\u202a-\u202e]", "", title)      # invisible direction marks (Dream 2000)
    t = _ascii_names(t.lower().translate(_ARABIC_DIGITS).replace("ى", "ي"))
    t = re.sub(r"\b(honor|realme|xiaomi|oppo|vivo|tecno|infinix)\s+(?:(?:هاتف|جوال|موبايل|ذكي)\s+)+(?=\d)", r"\1 ", t)
    t = re.sub(r"\b([a-z]+)\s+([45]g)\s+(\d{1,3}[a-z]?)\b(?!\s*(?:gb|g\b|tb|جيجا|تيرا|[/+]))", r"\1 \3 \2", t)   # "رينو 5G 15F" (2B) = Reno 15F 5G
    t = re.sub(r"\b(reno\s*\d{1,2})\s+([ft])\b", r"\1\2", t)    # "Oppo Reno15 F" is the 15F, not the 15; "Reno8 T"
    t = re.sub(r"\b(c\d{2})\s+y\b", r"\1y", t)                  # Realme "C21 Y"
    model, end = None, 0
    m = _IPHONE.search(t)
    if m:
        model = "iphone" + m.group(1) + (m.group(2) or "").replace(" ", "")
    if model is None:
        m = re.search(r"note\s*edge|spark\s*slim", t)
        if m:
            model = m.group(0).replace(" ", "")
    if model is None:
        m = re.search(r"iphone\s*(air|duo|se|ديو)(?![a-z\u0600-\u06ff])", t) or (re.search(r"\bapple\s+(\d{2})\b(?!\s*(?:gb|جيجا))", t)
                                                       if brand.lower() == "apple" else None)
        if m:
            model = "iphone" + m.group(1).replace("ديو", "duo")
    if model is None:
        m = _SERIES.search(t)
        if m and m.group(1) in ("honor", "oppo", "vivo", "realme", "tecno", "xiaomi"):
            # "Honor 600" names the phone, but not after a model code: "بوكو X8 برو (هدية ساعة شاومي 5)"
            code = next((c for c in _MODEL.finditer(t[:m.start()]) if not _NOT_MODEL.match(c.group(1))), None)
            if code:
                m = None
        if m:
            model, end = m.group(1).replace(" ", "") + m.group(2), m.end()
    if model is None:
        for mm in _MODEL.finditer(t):
            if not _NOT_MODEL.match(mm.group(1)):
                model, end = mm.group(1), mm.end()
                break
    if model is None:
        return None
    if re.match(r"(spark|camon|pova|pop)\d|sparkgo", model):
        brand = "tecno"                                # Tecno's series, whatever brand the listing names
    glued = re.fullmatch(r"([a-z]{1,2}\d{2})([45])g", model)    # "A084G" = A08 4G, "A155G" = A15 5G
    if glued:
        model = glued.group(1)
    if brand.lower() == "xiaomi" and model.startswith("note"):
        model = "redmi" + model          # "شاومي نوت 17" (Raya) is the Redmi Note 17 every other store lists
    if end:
        v = _VARIANT.match(t[end:end + 20])
        if v:
            var = re.sub(r"\s+", "", v.group(1)).replace("+", "plus")
            model += var
    sizes = [int(s) for s in _STORAGE.findall(t) + [a or b for a, b in _RAM_SLASH.findall(t)] + _STORAGE_SLASH.findall(t) if int(s) in _STORAGE_SIZES and int(s) >= 32]
    if tb := _TB.search(t):
        sizes.append(int(tb.group(1)) * 1024)
    if not sizes and (m := _STORAGE_WORD.search(t)):          # "بتخزين 128 وذاكرة رام 4 جيجا": no unit
        sizes.append(int(m.group(1)))
    storage = max(sizes) if sizes else 0
    b = brand.lower()
    if not one_version(b, model) and _FIVE_G.search(t) and not model.endswith("5g"):
        model += "5g"
    elif re.fullmatch(r"(xiaomi\d{2}t?|honor\d{3}|realme\d{2}|noteedge|gt\d{2})(pro|proplus|promax|lite|ultra|plus)?",
                      model):
        model += "5g"   # Xiaomi 17T, Honor 600, Realme 16, Note Edge, GT 30: 5G only, so no "5G" is the same phone
    elif b == "xiaomi" and re.fullmatch(r"redminote\d+(promax|proplus)", model):
        model += "5g"   # the Redmi Note Pro Max / Pro+ come only as 5G: a title without "5G" is the same phone   # the 4G and 5G versions of one model are different phones at different prices
    return f"{brand.lower()}|{model}|{storage}"


def tax_status(title: str) -> str | None:
    """'paid' / 'unpaid' when the listing says so, else None."""
    if TAX_UNPAID.search(title):
        return "unpaid"
    if TAX_PAID.search(title):
        return "paid"
    return None


_RAM = [re.compile(p, re.I) for p in (
    r"(?<!\d)(\d{1,2})\s*(?:gb|جيجا(?:\s*بايت|بايت)?)?\s*(?:ram|رام|رامات)",
    r"(?:ram|رام|رامات|ذاكرة وصول عشوائي|ذاكرة رام)[^0-9]{0,14}(\d{1,2})(?!\d)\s*(?:gb|جيجا)",
    r"ذاكرة\s*(\d{1,2})(?!\d)\s*(?:gb|جيجا)",                                   # Jumia: "ذاكرة 8 جيجابايت - سعة 256"
    r"(?<![\d.])(\d{1,2})\s*(?:gb)?\s*[/+]\s*(?:32|64|128|256|512)(?!\d)",       # 8/256, 8GB+256GB
    r"(?<!\d)(?:32|64|128|256|512)\s*(?:gb|جيجا(?:\s*بايت|بايت)?)?\s*/\s*(\d{1,2})(?!\d)",   # 256/8, 256 جيجابايت/8
    r"(?<!\d)(?:32|64|128|256|512)\s*gb\s*[,،]\s*(\d{1,2})\s*gb")]               # "128 GB, 6 GB"


def ram_gb(title: str) -> int | None:
    """A phone listing's RAM in GB when the title says it ("8/256", "رام 8 جيجا", "12GB RAM"), else None.
    The model key leaves RAM out (many stores don't name it), so 4/128 and 6/128 share one key."""
    t = (title or "").translate(_ARABIC_DIGITS)
    for r in _RAM:
        m = r.search(t)
        if m and 2 <= int(m.group(1)) <= 24:
            return int(m.group(1))
    return None


def other_stores(db, store: str, key: str | None, max_age: int = 12 * 3600,
                 ram: int | None = None) -> list[tuple[str, float, str]]:
    """Cheapest current price of the same phone on each other store: [(store, price, url)].
    With `ram`, a listing that names a different RAM is left out (4/128 is no cheaper 8/128)."""
    if not key or re.search(r"\|0(\||$)", key):
        return []   # storage unknown: comparing would mix 128GB and 512GB versions
    rows = db.con.execute(
        "SELECT store, last_price AS price, url, title FROM products "
        "WHERE model_key=? AND store<>? AND last_seen>=? AND oos_at IS NULL ORDER BY last_price",
        (key, store, int(time.time()) - max_age),
    ).fetchall()
    best: dict = {}
    for r in rows:
        if ram and (other := ram_gb(r["title"])) and other != ram:
            continue
        best.setdefault(r["store"], (r["store"], r["price"], r["url"]))
    return list(best.values())


def same_store_min(db, store: str, key: str | None, max_age: int = 12 * 3600) -> float | None:
    """Cheapest price of the same phone (any colour) on the same store."""
    if not key:
        return None
    row = db.con.execute(
        "SELECT MIN(last_price) FROM products WHERE model_key=? AND store=? AND last_seen>=?",
        (key, store, int(time.time()) - max_age),
    ).fetchone()
    return row[0] if row else None


_GENERIC = re.compile(r"(?<![\w-])([a-z0-9]+(?:-[a-z0-9]+)*)(?![\w-])")
_UNIT = re.compile(r"^\d+(gb|tb|mb|w|kw|mah|hz|l|ml|cm|mm|inch|in|k|hp|v|a|mp|fps|x|pcs|g|kg|m)$")
# specs that many different products share: wifi speed classes, memory, ports, CPUs and GPUs
_SPEC = re.compile(r"^(ac\d{3,4}|ax\d{3,5}|be\d{4,5}|n\d{3}|wifi\d\w*|ddr\d\w*|lpddr\d\w*|gddr\d\w*|"
                   r"usb\d\w*|pcie\d\w*|hdmi\d\w*|rtx\d+\w*|gtx\d+\w*|rx\d{3,4}\w*|i[3579]\d{4,5}\w*|"
                   r"r[3579]\d{4}\w*|\d{4,5}[hupkgf]x?\w?|m[1-5](pro|max|ultra)?|ip\d\d|bt\d\w*|"
                   r"\d+(gb|tb)\w*|\d+in1|\d+x\d+\w*|\d+(mah|wh|rpm|btu|dpi|lm|nits))$")


def generic_key(brand: str | None, title: str, min_len: int = 5) -> str | None:
    """Model number for non-phone products: 'شاشة سامسونج UA55DU7000UXEG 55 بوصة' -> 'samsung|ua55du7000uxeg'.

    Only tokens that mix letters and digits and are long enough to be a real model
    number; sizes and units (55, 2200w, 128gb) never count."""
    best = ""
    brand_flat = re.sub(r"[^a-z0-9]", "", (brand or "").lower())
    for tok in _GENERIC.findall(title.lower().translate(_ARABIC_DIGITS)):
        flat = tok.replace("-", "")
        if brand_flat and flat == brand_flat:
            continue   # 'insta360' is the maker, not a model
        if len(flat) < min_len or _UNIT.match(flat) or _SPEC.match(flat) or not re.search(r"[a-z]", flat) \
                or not re.search(r"\d", flat):
            continue
        if len(flat) > len(best):
            best = flat
    if not best:
        return None
    return f"{(brand or '').lower()}|{best}"


# new flagships never sell for less than this: a lower "price" is used, refurbished, a part or a wrong listing
FLAGSHIP_FLOORS = [
    (re.compile(r"^samsung\|(s2[3-9]ultra|z?fold\d|z?flip\d)"), 25000),
    (re.compile(r"^samsung\|s2[4-9](plus|\+)?\|"), 18000),
    (re.compile(r"^apple\|iphone1[5-9]pro(max)?\|"), 30000),
    (re.compile(r"^apple\|iphone1[6-9]\|"), 25000),
]


def below_flagship_floor(model_key: str | None, price: float) -> bool:
    return bool(model_key) and any(rx.search(model_key) and price < floor for rx, floor in FLAGSHIP_FLOORS)


USED = re.compile(r"\brenewed\b|\brefurb(?:ished)?\b|\((?:original )?used\)|\bused[\s-]+like\b|\blike[\s-]+new\b|"
                  r"\bpre-?owned\b", re.I)
_USED_AR = re.compile(r"(?<!غير )(?<!مش )(?<!ليس )(?:مستعمل|مجدد)")
_ELECTRONICS = frozenset({"mobiles", "لابتوب وكمبيوتر", "تابلت", "تلفزيونات", "كاميرات"})     # a cream renews skin


def is_used(title: str, category: str | None = None) -> bool:
    """The listing says it's a used or a renewed one."""
    return bool(USED.search(title) or category in _ELECTRONICS
                and _USED_AR.search(re.sub("[\u064b-\u0652]", "", title)))


def product_key(brand: str | None, title: str, category: str | None) -> str | None:
    """Key that is the same for the same product on every store (None = can't tell).
    An untaxed / international version is a different offer: it only meets other untaxed ones. So is a renewed one:
    Jumia's "RENEWED آيفون 13 مجدد" was the cheapest iPhone 13 in the country."""
    key = _product_key(brand, title, category)
    if key and is_used(title, category):
        key += "|used"
    elif key and tax_status(title) == "unpaid":
        key += "|unpaid"
    return key


def _product_key(brand: str | None, title: str, category: str | None) -> str | None:
    if category == "mobiles":
        return model_key(brand, title)
    if category in ("لابتوب وكمبيوتر", "تابلت"):
        # a family code ('15irx9') covers several configurations at different prices: only a full SKU counts
        return generic_key(brand, title, min_len=8)
    return generic_key(brand, title)


def previous_model(model_key: str, step: int = -1) -> str | None:
    """Last year's model at the same storage: samsung|s26fe|256 -> samsung|s25fe|256 (step=+1: next year's).

    None where the number names a tier rather than a year (Honor X7e vs X6e, Vivo Y/V lines)."""
    parts = (model_key or "").split("|")
    if len(parts) < 2:
        return None
    m = re.match(r"^([a-z]*?)(\d+)(.*)$", parts[1])
    if not m or int(m.group(2)) + step < 1:
        return None
    brand, pre = parts[0], m.group(1)
    if (brand == "honor" and pre == "x") or (brand == "vivo" and pre in ("y", "v")):
        return None
    return "|".join([brand, f"{pre}{int(m.group(2)) + step}{m.group(3)}", *parts[2:]])


def next_model(model_key: str) -> str | None:
    """Next year's model at the same storage: samsung|s25fe|256 -> samsung|s26fe|256."""
    return previous_model(model_key, +1)
