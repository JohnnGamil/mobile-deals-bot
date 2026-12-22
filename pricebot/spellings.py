"""One dictionary of how people and stores write the same thing, for the bot's search and the Mini App's.

"تلاجة" / "ثلاجة" / "fridge", "غسالة 8 كيلو" / "8 كجم" / "8kg", "شاشة 55 بوصة" / 'tv 55"': whatever the
person types has to find what every store calls it. Everything here is written normally; it is normalised
(one alef, ه for ة, ي for ى) when the module loads.

"a&b" is both words, anywhere in the title ("قلاية فيليبس هوائية"). A row is (spellings, wider names): the wider names also count as the thing, but asking for one of them
means only it ("لابتوب" finds a ThinkPad; "thinkpad" doesn't find every laptop)."""
from __future__ import annotations

import re

THINGS: list[tuple[str, str]] = [
    ("ثلاجة|تلاجة|ثلاجات|تلاجات|refrigerator|fridge", ""),
    ("ديب فريزر|فريزر|ديب فريزار|فريزار|deep freezer|freezer|chest freezer", ""),
    ("غسالة أطباق|غسالة اطباق|غسالة صحون|غسالة مواعين|غسالات اطباق|dishwasher|dish washer|dish washing machine", ""),
    ("غسالة|غسالات|washing machine|washer", ""),
    ("تكييف|تكييفات|تكيف|مكيف|مكيفات|air conditioner|air conditioning|air condition|split ac", ""),
    ("شاشة كمبيوتر|شاشة جيمنج|شاشة العاب|شاشة ألعاب|شاشة جيمينج|gaming monitor|computer monitor|monitor|مونيتور", ""),
    ("شاشة تلفزيون|تلفزيون|تليفزيون|تلفزيونات|تلفاز|شاشة|شاشات|television|smart tv|tv", ""),
    ("بوتاجاز|بوتجاز|بوتوجاز|بوتاجازات|gas cooker|cooker|gas stove", ""),
    ("ميكروويف|ميكرويف|مايكروويف|مايكرويف|ميكرووف|microwave", ""),
    ("قلاية هوائية|قلاية&هوائية|قلاية بدون زيت|مقلاة هوائية|قلاية كهربائية|اير فراير|ايرفراير|إير فراير|air fryer|airfryer", ""),
    ("مكنسة|مكانس|vacuum cleaner|vacuum", ""),
    ("سخان مياه|سخان ميه|سخان ماء|سخان|water heater", ""),
    ("خلاط|بلندر|blender", ""),
    ("مكواة|iron", ""),
    ("مروحة|مراوح|fan", ""),
    ("دفاية|دفايات|مدفأة|دفاية زيت|heater", ""),
    ("لابتوب|لاب توب|لابتوبات|لاب|laptop|notebook",
     "ماك بوك|ماكبوك|macbook|vivobook|ideapad|thinkpad|zenbook|inspiron|vostro|latitude|pavilion|victus|omen|"
     "chromebook|elitebook|probook|thinkbook"),
    ("ماك بوك|ماكبوك|macbook", ""),
    ("ايباد|آيباد|اي باد|آي باد|ipad", ""),
    ("تابلت|تاب|tablet|tab", "ايباد|آيباد|اي باد|ipad|matepad|ميت باد|ماتباد|جهاز لوحي|اللوحي"),
    ("ايربودز|اير بودز|إيربودز|airpods|air pods", ""),
    ("سماعة|سماعات|headphones|headphone|earphones|earphone|earbuds|headset", "ايربودز|airpods|freebuds"),
    ("ابل واتش|آبل واتش|ساعة ابل|ساعة أبل|ساعة آبل|ساعات ابل|ساعة ايفون|apple watch|ابل&ساعه|ابل&ساعة|apple&watch", ""),
    ("ساعة ذكية|ساعات ذكية|ساعة سمارت|سمارت واتش|سمارت ووتش|smart watch|smartwatch",
     "ساعة ابل|ابل واتش|apple watch|galaxy watch|جالاكسي واتش"),
    ("بلايستيشن 5|بلاي ستيشن 5|بلاستيشن 5|سوني 5|playstation 5|ps5|ps 5", ""),
    ("بلايستيشن 4|بلاي ستيشن 4|بلاستيشن 4|playstation 4|ps4|ps 4", ""),
    ("بلايستيشن|بلاي ستيشن|بلاستيشن|playstation", "ps5|ps4"),
    ("اكس بوكس|إكس بوكس|xbox", ""),
    ("باور بانك|باوربانك|باور بنك|بور بانك|power bank|powerbank", ""),
    ("شاحن|شواحن|charger", ""),
    ("راوتر|روتر|router", ""),
    ("طابعة|طابعات|برنتر|printer", ""),
    ("هارد ديسك|هارد|hard disk|hard drive|hard", "hdd|ssd"),
    ("كيبورد|لوحة مفاتيح|لوحه المفاتيح|keyboard", ""),
    ("ماوس|موس|mouse", ""),
    ("كاميرا مراقبة|كاميرات مراقبة|كاميرا المراقبة|security camera|surveillance camera|cctv", ""),
    ("كاميرا|كاميرات|camera", ""),
    ("فلاشة|فلاش ميموري|فلاشه|flash drive|flash memory", ""),
    ("جراب|كفر|كفرات|جرابات|case|cover", ""),
    ("شفاط|hood", ""),
    ("فرن|افران|oven", ""),
    ("عجانة|عجان|stand mixer|dough mixer|mixer", ""),
    ("مفرمة|كبة|chopper|meat grinder", ""),
    ("غلاية|كاتل|غلاية مياه|kettle", ""),
    ("توستر|محمصة خبز|toaster", ""),
    ("ماكينة قهوة|مكنة قهوة|ماكينة القهوة|ماكينة اسبريسو|coffee maker|coffee machine|espresso machine", ""),
    ("مكنة حلاقة|ماكينة حلاقة|ماكينة الحلاقة|shaver|trimmer", ""),
    ("سشوار|مجفف شعر|مجفف الشعر|hair dryer", ""),
    ("برفان|برفيوم|عطر|عطور|بارفان|perfume|parfum|eau de toilette", ""),
    ("حفاضات|حفاضه|حفاظات|بامبرز|diapers|diaper|pampers", ""),
    ("شامبو|shampoo", ""),
    ("كوتشي|كوتش|حذاء رياضي|حذاء&رياضي|سنيكرز|sneakers|sneaker|running shoes", ""),
    ("شنطة|شنط|حقيبة|حقائب|bag|backpack", ""),
    ("مرتبة|مراتب|mattress", ""),
    ("كنبة|كنب|اريكة|أريكة|sofa|couch", ""),
    ("كرسي|كراسي|chair", ""),
    ("دراجة|دراجات|عجلة|bicycle|bike", ""),
    ("زيت|oil", ""),
    ("قهوة|coffee", ""),
    ("شاي|tea", ""),
    ("سكوتر|اسكوتر|scooter", ""),
    ("عصارة|juicer", ""),
    ("شوكولاتة|شيكولاتة|شوكولاته|chocolate", ""),
    ("واقي شمس|صن بلوك|صن سكرين|sunscreen|sunblock|sun screen", ""),
    ("مبرد مياه|كولدير|كولدير مياه|water dispenser", ""),
    ("سماعة بلوتوث|speaker|speakers|سبيكر|مكبر صوت", ""),
]
# brand and model words: the same name, not the maker's whole range ("redmi" isn't every Xiaomi)
NAMES: list[tuple[str, str]] = [
    ("سامسونج|سامسونغ|سمسونج|samsung", "galaxy|جالاكسي|جالكسي|جلاكسي"),
    ("جالاكسي|جالكسي|جلاكسي|galaxy", "samsung|سامسونج"),
    ("ايفون|آيفون|أيفون|اي فون|آي فون|ايفن|iphone", ""),
    ("ابل|أبل|آبل|apple", "iphone|ايفون|ipad|ايباد|macbook|ماك بوك|airpods"),
    ("شاومي|شياومي|شاومى|xiaomi", "redmi|poco|ريدمي|بوكو"),
    ("ريدمي|redmi", ""), ("بوكو|poco", ""),
    ("اوبو|أوبو|oppo", ""), ("رينو|reno", ""),
    ("ريلمي|ريل مي|realme", ""), ("فيفو|vivo", ""),
    ("هونر|اونر|هونور|أونر|honor", ""), ("هواوي|هواواي|huawei", ""),
    ("انفينكس|انفنكس|إنفينيكس|انفينيكس|انفنيكس|infinix", ""),
    ("تكنو|تيكنو|tecno", ""), ("ايتل|آيتل|itel", ""), ("نوكيا|nokia", ""), ("موتورولا|motorola", ""),
    ("ون بلس|وان بلس|oneplus|one plus", ""), ("جوجل|google", "pixel|بيكسل"), ("بيكسل|بكسل|pixel", ""),
    ("ال جي|إل جي|الجي|lg", ""), ("سوني|sony", ""), ("مايكروسوفت|microsoft", ""), ("نينتندو|نينتيندو|nintendo", ""),
    ("لينوفو|lenovo", ""), ("اتش بي|إتش بي|hp", ""), ("ديل|dell", ""), ("اسوس|أسوس|ازوس|asus", ""),
    ("ايسر|أيسر|acer", ""), ("ام اس اي|إم إس آي|msi", ""),
    ("توشيبا|toshiba", ""), ("شارب|sharp", ""), ("تورنيدو|tornado", ""), ("فريش|fresh", ""),
    ("يونيون اير|يونيونير|يونيون إير|unionaire|union air", ""), ("كاريير|كارير|carrier", ""),
    ("ميديا|midea", ""), ("بيكو|beko", ""), ("وايت بوينت|white point|whitepoint", ""), ("زانوسي|zanussi", ""),
    ("اريستون|أريستون|ariston", ""), ("كريازي|kiriazi", ""), ("بوش|bosch", ""), ("هاير|haier", ""),
    ("جري|gree", ""), ("اليكترولوكس|الكترولوكس|electrolux", ""), ("انديست|إنديست|indesit", ""),
    ("هوفر|hoover", ""), ("يونيفرسال|universal", ""), ("باناسونيك|panasonic", ""), ("هيتاشي|hitachi", ""),
    ("فيليبس|فيلبس|philips", ""), ("براون|braun", ""), ("تيفال|tefal", ""), ("مولينكس|moulinex", ""),
    ("كينوود|kenwood", ""), ("بلاك اند ديكر|بلاك أند ديكر|بلاك ديكر|black+decker|black & decker|black and decker", ""),
    ("سوكاني|sokany", ""), ("جي بي ال|jbl", ""), ("انكر|أنكر|anker", ""), ("تي سي ال|tcl", ""),
    ("هايسنس|hisense", ""), ("كانون|canon", ""), ("نيكون|nikon", ""), ("دي لينك|d-link|dlink|d link", ""),
    ("تي بي لينك|tp-link|tplink|tp link", ""), ("جارمن|جارمين|garmin", ""), ("امازفيت|أمازفيت|amazfit", ""),
    ("برو ماكس|بروماكس|pro max|promax", ""), ("برو بلس|pro plus|pro+", ""), ("برو|pro", ""), ("ماكس|max", ""),
    ("الترا|ألترا|أولترا|اولترا|التره|ultra", ""), ("بلس|plus", ""), ("لايت|lite", ""), ("ميني|mini", ""),
    ("فولد|fold", ""), ("فليب|flip", ""), ("نوت|note", ""), ("ايدج|إيدج|edge", ""), ("نوفا|nova", ""),
    ("هوت|hot", ""), ("سمارت|smart", ""), ("سبارك|spark", ""), ("كامون|camon", ""), ("ماجيك|magic", ""),
    ("اير|إير|air", ""), ("تورينو|torino", ""), ("واتش|ووتش|watch", ""), ("انفرتر|إنفرتر|inverter", ""),
]

# a size with its unit, however it is written: canonical name -> what may follow the number
UNITS: dict[str, str] = {
    "kg": r"كيلو ?جرامات|كيلو ?جرام|كيلو|كجم|كج|كغم|kgs|kg|kilo",
    "inch": r"بوصات|بوصه|بوصة|انش|إنش|inches|inch|\"|''|″|”",
    "hp": r"احصنه|حصان|hp",
    "tb": r"تيرا ?بايت|تيرابيت|تيرا|ترا|tb",
    "gb": r"جيجا ?بايت|جيجا ?بايب|جيجا ?بيت|جيجا|جيجة|gb|gega|giga",
    "liter": r"لترات|لتر|liters|liter|litres|litre|ltr|l",
    "watt": r"وات|واط|watts|watt|w",
    "burner": r"شعلات|شعله|عيون|عين|burners|burner",
    "mah": r"مللي ?امبير|ملي ?امبير|مللي|امبير|mah",
}
_NUMBER = r"(?<![\d.])(\d{1,5}(?:[.,]\d{1,2})?)"
_EDGE = r"(?![0-9a-z\u0621-\u064a])"
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")
_AR_NORMAL = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"})


def norm(text: str) -> str:
    return (text or "").lower().translate(_AR_DIGITS).translate(_AR_NORMAL)


_UNIT_RX = {u: re.compile(_NUMBER + r"\s*-?\s*(?:" + norm(rx) + r")" + (_EDGE if u != "inch" else
            r"(?![0-9a-z\u0621-\u064a])")) for u, rx in UNITS.items()}


def number(text: str) -> str:
    """'1.50' / '1,5' -> '1.5'."""
    n = text.replace(",", ".")
    return n.rstrip("0").rstrip(".") if "." in n else n


class Alts(set):
    """One word or phrase of a search: any of these in the title will do. `bound`: the dictionary's words, which
    must start a word ("iron" isn't in "environment"); rx: a size, matched with its unit, not as plain text."""
    bound: bool = False
    rx: re.Pattern | None = None
    unit: str | None = None
    thing: bool = False
    asked: str = ""


def _groups():
    out = []
    for table, thing in ((THINGS, True), (NAMES, False)):
        for spell, wider in table:
            names = list(dict.fromkeys(norm(w).strip() for w in spell.split("|") if w.strip()))
            more = [norm(w).strip() for w in wider.split("|") if w.strip()]
            out.append((names, names + [w for w in more if w not in names], thing))
    return out


GROUPS = _groups()
# spelling -> its group (the first group that lists it), longest first so "غساله اطباق" wins over "غساله"
_WHERE: dict[str, int] = {}
for _i, (_names, _all, _thing) in enumerate(GROUPS):
    for _n in (n for n in _names if "&" not in n):
        _WHERE.setdefault(_n, _i)
_PHRASE = re.compile(r"(?<![0-9a-z\u0621-\u064a])(?:وال|بال|لل|ال)?(" +
                     "|".join(re.escape(w) for w in sorted(_WHERE, key=len, reverse=True)) +
                     r")(?![0-9a-z\u0621-\u064a])")
# "iphone17", "ايفون17", "a57256": a dictionary name written against its number
_GLUED = re.compile(r"(?<![0-9a-z\u0621-\u064a])(" + "|".join(
    re.escape(w) for w in sorted((n for ns, _, t in GROUPS if not t for n in ns if len(n) >= 4 and " " not in n and "&" not in n),
                                 key=len, reverse=True)) + r")(\d{1,3})(?![0-9])")


def split_glued(text: str) -> str:
    """'ايفون17 بروماكس' -> 'ايفون 17 برو ماكس'."""
    return _GLUED.sub(r"\1 \2", text).replace("بروماكس", "برو ماكس").replace("promax", "pro max")


def things(text: str) -> tuple[list[Alts], str]:
    """The dictionary's words in a normalised query, in order, and what is left of it."""
    out = []

    def take(m: re.Match) -> str:
        names, every, thing = GROUPS[_WHERE[m.group(1)]]
        a = Alts(every)
        a.bound, a.thing, a.asked = True, thing, m.group(1)
        out.append(a)
        return f" \x00{len(out) - 1}\x00 "
    return out, _PHRASE.sub(take, text)


def _size(n: str, unit: str) -> Alts:
    n = number(n)
    num = r"(?<![\d.])" + re.escape(n) + (r"(?:[.,]?0{1,2})?" if "." in n else r"(?:[.,]0{1,2})?")
    units = norm(UNITS[unit])
    a = Alts({n})
    a.unit = unit
    if unit == "inch":            # many titles leave the unit out ("شاشة LG 55 سمارت"); any other unit is another size
        others = "|".join(norm(rx) for u, rx in UNITS.items() if u != "inch") + r"|hz|هرتز|سم|cm|mm|مم|%|k\b"
        a.rx = re.compile(num + r"(?![\d.]\d|\d)(?!\s*-?\s*(?:" + others + r")" + _EDGE + r")(?![a-z])|" +
                          num + r"\s*-?\s*(?:" + units + r")")
    elif unit == "gb":            # RAM too: "16/512", "8+256"
        if float(n) >= 32:        # storage: often the bare number ("8/256")
            a.rx = re.compile(r"(?<![0-9a-z.])" + re.escape(n) + r"(?!\d|\.\d)(?!\s*(?:hz|هرتز|وات|w\b|بوصه|لتر))")
        else:
            a.rx = re.compile(num + r"\s*-?\s*(?:(?:" + units + r"|g)" + _EDGE + r"|[/+]\s*\d{2,4})|"
                              r"(?<!\d)\d{2,4}\s*(?:" + units + r")?\s*[/+]\s*" + re.escape(n) + r"(?!\d)")
    elif unit == "tb":
        a.rx = re.compile(num + r"\s*-?\s*(?:" + units + r")" + _EDGE + rf"|(?<!\d){int(float(n) * 1024)}(?!\d)")
        if n in ("1", "2"):
            a.add(str(int(n) * 1024))
    else:
        a.rx = re.compile(num + r"\s*-?\s*(?:" + units + r")" + ("" if unit == "burner" else _EDGE) +
                          (r"|(?:حصان|hp)\s*" + num + r"(?![\d.])" if unit == "hp" else ""))     # "حصان 1.5"
    return a


_RAM_WORD = r"(?:\s*(?:رامات|رام|ram)(?![0-9a-z\u0621-\u064a]))?"


def sizes(text: str, first: int = 0) -> tuple[list[Alts], str]:
    """The sizes ("8 كيلو", '55"', "1.5hp") in a normalised query, and what is left of it."""
    out = []
    for unit in UNITS:
        rx = re.compile(_UNIT_RX[unit].pattern + (_RAM_WORD if unit == "gb" else ""))

        def take(m: re.Match) -> str:
            out.append(_size(m.group(1), unit))
            return f" \x01{len(out) - 1}\x01 "
        text = rx.sub(take, text)

    def decimal(m: re.Match) -> str:                     # "تكييف 1.5": one number, not a 1 and a 5
        n = number(m.group(0))
        a = Alts({n})
        a.rx = re.compile(r"(?<![\d.])" + re.escape(n) + (r"0?" if "." in n else r"(?:[.,]0+)?") + r"(?!\d|[.,]\d)")
        out.append(a)
        return f" \x01{len(out) - 1}\x01 "
    text = re.sub(r"(?<![\d.a-z])\d{1,3}[.,]\d{1,2}(?![\d.a-z])", decimal, text)
    return out, text


def size_tokens(text: str) -> list[str]:
    """'سعة 8 كجم' -> ['8kg'], '1.5 حصان' -> ['1_5hp']: one token per size, whatever the unit's spelling
    (the Mini App's index holds these, and its search box asks for them); '1.5' is '1p5'."""
    t = norm(text)
    out = []
    for unit, rx in _UNIT_RX.items():
        out += [number(m.group(1)).replace(".", "p") + unit for m in rx.finditer(t)]
    for ram, rom in re.findall(r"(?<![\d./])(\d{1,2})\s*(?:gb)?\s*[/+]\s*(64|128|256|512)(?!\d)", t):
        out += [ram + "gb", rom + "gb"]
    return [w.replace("1024gb", "1tb") for w in out]


def for_app() -> dict:
    """The dictionary as the Mini App reads it: [is it a thing, how many are its own names, every spelling...]."""
    return {"g": [[int(thing), len(names), *every] for names, every, thing in GROUPS],
            "u": {u: norm(rx) for u, rx in UNITS.items()}}
