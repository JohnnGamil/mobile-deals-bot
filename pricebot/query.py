"""Understanding a price question: "سامسونج تحت 15000", "موبايل من 10 لـ 20 ألف", "لابتوب في حدود 30k".

parse_budget() splits the text into the words to search for and a price range. A number
only counts as a price next to a budget word (تحت، من .. لـ، في حدود ...) or a currency /
thousands word (ألف، جنيه، k), so "A57 256" or "ثلاجة 18 قدم" stay plain searches.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")
# a whole number of its own (not the "7-13620" of "i7-13620h") and not a size ("max 8 كيلو", "لحد 55 بوصة")
_AMOUNT = (r"(\d+(?:[.,]\d+)*)(?![\d.,]*\d)\s*(ألف|الف|آلاف|الاف|k|K|ك)?(?:\s*(?:ج\.م|جنيه|جنية|ج|egp|le|pounds?))?(?!\w)"
        r"(?!\s*(?:كيلو|كجم|كج|kg|لتر|liters?|litres?|بوص[ةه]|انش|inch|\"|حصان|hp|جيجا|gb|tb|تيرا|وات|واط|watt|قدم|mah|مللي|هرتز|hz|شعل[ةه]|"
        r"فرد|قطع|شهر|سنين|سم|cm|mm)(?!\w))")
_NUM = r"(?<![\w.\-])" + _AMOUNT
_TO = r"\s*(?:لـ|ل|الى|إلى|الي|لحد|to|-|–|و|and)\s*"

_RANGE = re.compile(r"(?:من|بين|between|from)?\s*" + _NUM + _TO + _AMOUNT, re.I)
_UNDER = re.compile(r"(?:تحت|اقل من|أقل من|اقل|أقل|لحد|لغاية|لغايه|بميزانية|بميزانيه|ميزانيتي|ميزانية|ميزانيه|budget(?: of)?|معايا|بحد اقصى|بحد أقصى|مش اكتر من|مش أكتر من|"
                    r"ما يزيدش عن|under|below|less than|max|up to|<)\s*" + _NUM, re.I)
_OVER = re.compile(r"(?:فوق|اكتر من|أكتر من|اكثر من|أكثر من|over|above|more than|min|>)\s*" + _NUM, re.I)
_ABOUT = re.compile(r"(?:في حدود|فى حدود|حوالي|حوالى|تقريبا|تقريباً|around|about|~)\s*" + _NUM, re.I)
_PLAIN = re.compile(r"(?<![\w.])" + r"(\d+(?:[.,]\d+)*)\s*(ألف|الف|آلاف|الاف|k|K)(?![\w])|"
                    r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)\s*(?:ج\.م|جنيه|جنية|egp)(?![\w])", re.I)
_FILLER = re.compile(r"(?:^|\s)(?:عايز|عاوز|محتاج|ابغى|نفسي في|هات|ورّيني|وريني|اقترح|اقترحلي|رشحلي|رشح|افضل|أفضل|ارخص|أرخص|cheapest|"
                     r"احسن|أحسن|ب|بـ|في|سعر|بسعر|ميزانية|ميزانيتي|ميزانيه|budget|best|for)(?=\s|$)")


@dataclass
class Budget:
    words: str
    low: float | None = None
    high: float | None = None

    @property
    def any(self) -> bool:
        return self.low is not None or self.high is not None


def _value(num: str, unit: str | None) -> float:
    n = num.replace(",", "") if num.count(",") and all(len(p) == 3 for p in num.split(",")[1:]) else num.replace(",", ".")
    v = float(n)
    if unit:
        v *= 1000
    return v


def parse_budget(text: str) -> Budget:
    t = " " + (text or "").translate(_DIGITS).strip() + " "
    low = high = None
    m = _RANGE.search(t)
    if m and (m.group(2) or m.group(4) or re.search(r"(?:من|بين|between|from)\s*\d", m.group(0), re.I)
              or float(m.group(3).replace(",", "")) >= 1000):
        a, b = _value(m.group(1), m.group(2)), _value(m.group(3), m.group(4))
        if m.group(4) and not m.group(2) and a < 1000:      # "من 10 لـ 20 ألف": the ألف covers both
            a *= 1000
        if a > b:
            a, b = b, a
        if b >= 100:
            low, high = a, b
            t = t[:m.start()] + " " + t[m.end():]
    if high is None and (m := _UNDER.search(t)):
        high = _value(m.group(1), m.group(2))
        t = t[:m.start()] + " " + t[m.end():]
    if low is None and (m := _OVER.search(t)):
        low = _value(m.group(1), m.group(2))
        t = t[:m.start()] + " " + t[m.end():]
    if low is None and high is None and (m := _ABOUT.search(t)):
        v = _value(m.group(1), m.group(2))
        low, high = round(v * 0.85), round(v * 1.1)
        t = t[:m.start()] + " " + t[m.end():]
    if low is None and high is None and (m := _PLAIN.search(t)):
        v = _value(m.group(1), m.group(2)) if m.group(1) else _value(m.group(3), None)
        low, high = round(v * 0.85), round(v * 1.1)            # "موبايل 15 ألف" means about that
        t = t[:m.start()] + " " + t[m.end():]
    for v in (low, high):
        if v is not None and v < 10:                            # "تحت 5" is not a budget
            return Budget(words=(text or "").strip())
    words = _FILLER.sub(" ", t) if (low is not None or high is not None) else t
    words = re.sub(r"\s+", " ", words).strip(" ،,.-")
    return Budget(words=words, low=low, high=high)


# general words that name a whole section ("موبايل تحت 15000"); product words like "مناديل" stay search words
SECTION_WORDS = {
    "mobiles": ["موبايل", "موبايلات", "تليفون", "تلفون", "هاتف", "phone", "mobile", "smartphone"],
    "لابتوب وكمبيوتر": ["لابتوب", "لاب توب", "laptop", "notebook", "كمبيوتر"],
    "تابلت": ["تابلت", "tablet", "ايباد", "آيباد", "ipad"],
    "تلفزيونات": ["تلفزيون", "تليفزيون", "تلفزيونات", "شاشة تلفزيون", "tv"],
    "ثلاجات وديب فريزر": ["ثلاجة", "ثلاجه", "تلاجة", "تلاجه", "ديب فريزر", "fridge"],
    "غسالات": ["غسالة", "غساله"],
    "تكييفات ومراوح": ["تكييف", "تكييفات", "مكيف", "مروحة"],
    "سماعات وصوتيات": ["سماعة", "سماعه", "سماعات", "ايربودز", "headphones", "earbuds"],
    "ساعات ذكية": ["ساعة ذكية", "ساعه ذكيه", "سمارت واتش", "smartwatch", "ساعة"],
    "بوتاجازات وأفران": ["بوتاجاز", "بوتجاز", "فرن", "ميكروويف"],
    "مكانس وتنظيف": ["مكنسة", "مكنسه"],
    "كاميرات": ["كاميرا", "camera"],
    "ألعاب وبلايستيشن": ["بلايستيشن", "بلاي ستيشن", "playstation", "جهاز العاب"],
}


_IPHONE = re.compile(r"(?:^|\s)(ايفون|آيفون|أيفون|[اآأ]ي فون|iphone)(?=\s|$)", re.I)


def names_other_section(title: str, section: str) -> bool:
    """The title names a different kind of product and never this one: 'تلفزيون ... 75 بوصة' under laptops."""
    t = " " + " ".join(re.sub(r"[^\w\s]", " ", (title or "").lower()).split()) + " "
    has = lambda names: any(f" {n} " in t for n in names)
    if has(SECTION_WORDS.get(section, [])):
        return False
    return any(has(names) for s, names in SECTION_WORDS.items() if s not in (section, "mobiles"))


# sections that also hold accessories: a word naming the main thing means the main thing
MAIN_ITEM = {
    "لابتوب": r"لابتوب|لاب توب|laptop|notebook|ماك بوك|ماكبوك|macbook|vivobook|ideapad|thinkpad|zenbook|"
              r"inspiron|vostro|latitude|pavilion|victus|omen|aspire|nitro|swift|legion|yoga|tuf|rog|chromebook",
}
MAIN_ITEM.update({"لاب توب": MAIN_ITEM["لابتوب"], "laptop": MAIN_ITEM["لابتوب"], "notebook": MAIN_ITEM["لابتوب"]})


def main_item_pattern(words: str) -> str | None:
    t = " " + " ".join((known_words(words) or "").lower().split()) + " "
    return next((rx for name, rx in MAIN_ITEM.items() if f" {name} " in t), None)


def known_words(words: str) -> str:
    """'تكيف شارب' -> 'تكييف شارب', 'fridge' -> 'ثلاجة': the spelling the section lists here use (spellings.py knows the rest)."""
    global _KNOWN
    from .catalog import normalize_text
    from .spellings import GROUPS, _PHRASE, _WHERE
    if _KNOWN is None:
        listed = {}
        for names in [*SECTION_WORDS.values(), MAIN_ITEM]:
            for n in names:
                listed.setdefault(normalize_text(n), n)
        _KNOWN = (listed, {i: next((listed[a] for a in own if a in listed), None)
                           for i, (own, _, thing) in enumerate(GROUPS) if thing})
    listed, by_group = _KNOWN
    text = " " + " ".join((words or "").lower().split()) + " "
    if any(f" {n} " in text for n in listed.values()):
        return words
    norm = " " + " ".join(normalize_text(words or "").split()) + " "
    for m in _PHRASE.finditer(norm):
        if name := by_group.get(_WHERE[m.group(1)]):
            return " ".join((norm[:m.start(1)] + name + norm[m.end(1):]).split())
    return words


_KNOWN = None


_FOR_A_PHONE = re.compile(r"(?<!\w)(?:ال)?(?:جراب|جرابات|كفر|كفرات|اسكرين[ةه]?|سكرين[ةه]?|واقي|حماي[ةه]|لاصق[ةه]?|شاحن|شواحن|كابل|وصل[ةه]|سماع[ةه]|سماعات|"
                          r"ساع[ةه]|حامل|ستاند|باور بانك|باوربانك|بطاري[ةه]|غطاء)(?!\w)")
_FOR_A_PHONE_EN = re.compile(r"(?<![a-z])(?:cases?|covers?|chargers?|cables?|screen protectors?|holders?|stands?|earphones?|headphones?|watch|buds|"
                             r"earbuds|power ?banks?)(?![a-z])", re.I)


def asks_for_an_add_on(words: str) -> bool:
    """"كفرات ايفون", "iphone case": something for a phone. ("ايفون بشاحن" is the phone.)"""
    phone = re.search(r"ايفون|آيفون|أيفون|[اآأ]ي فون|iphone|موبايل|تليفون|تلفون|هاتف|phone|mobile", words or "", re.I)
    if not phone:
        return False
    return bool(_FOR_A_PHONE.search(words, 0, phone.start()) or _FOR_A_PHONE_EN.search(words)
                or re.search(r"(?<!\S)(?:جراب|جرابات|كفر|كفرات|كفارات|اسكرينة|اسكرينه|سكرينه)(?!\S)", words[phone.end():]))


def split_section(words: str) -> tuple[str | None, str]:
    """'موبايل سامسونج' -> ('mobiles', 'سامسونج'); 'ديب فريزر' -> ('ثلاجات وديب فريزر', ''); 'مناديل' -> (None, 'مناديل')."""
    if asks_for_an_add_on(words):
        return None, words.strip()
    if _IPHONE.search(words or ""):                 # iPhones are Apple phones: not iPads or Macs
        rest = _IPHONE.sub(" ", words)
        return "mobiles", " ".join(("apple " + rest).split())
    words = known_words(words)
    text = " " + " ".join((words or "").lower().split()) + " "
    for section, names in SECTION_WORDS.items():
        for name in sorted(names, key=len, reverse=True):
            if f" {name} " in text:
                return section, " ".join(text.replace(f" {name} ", " ", 1).split())
    return None, (words or "").strip()


def has_budget_words(text: str) -> bool:
    """'موبايل تحت 15000' / 'من 10 لـ 20 ألف' -> True; 'ثلاجة توشيبا 15000' (a target price) -> False."""
    t = " " + (text or "").translate(_DIGITS) + " "
    return bool(_UNDER.search(t) or _OVER.search(t) or _ABOUT.search(t)
                or re.search(r"(?:من|بين|between|from)\s*\d[\d,.]*\s*(?:ألف|الف|k)?" + _TO + r"\d", t, re.I))


_PER_MONTH = r"(?:في الشهر|فى الشهر|فالشهر|ف الشهر|بالشهر|كل شهر|شهريا|شهرياً|شهري|/\s*شهر|a month|per month|/\s*month|monthly)"
_MONTHLY = re.compile(r"(?:(?:قسطه|قسطها|قسط|بقسط|القسط|اقساط|أقساط)\s*(?:شهري\s*)?(?:لحد|تحت|مش اكتر من|حوالي|في حدود)?\s*)?"
                      + _NUM + r"\s*" + _PER_MONTH, re.I)
_MONTHLY2 = re.compile(r"(?:قسطه|قسطها|بقسط|قسط)\s*(?:شهري\s*)?(?:لحد|تحت|مش اكتر من|حوالي|في حدود)?\s*" + _NUM, re.I)


def parse_monthly(text: str) -> tuple[float | None, str]:
    """'موبايل قسطه 2000 في الشهر' -> (2000, 'موبايل'); 'S26 تقسيط' -> (None, unchanged)."""
    t = (text or "").translate(_DIGITS)
    m = _MONTHLY.search(t) or _MONTHLY2.search(t)
    if not m:
        return None, text
    value = _value(m.group(1), m.group(2))
    if not 100 <= value <= 100000:
        return None, text
    rest = (t[:m.start()] + " " + t[m.end():])
    rest = re.sub(r"(?:^|\s)(?:بال)?(?:تقسيط|قسط|اقساط|أقساط)(?=\s|$)|(?:بدون|من غير)\s+(?:فوايد|فوائد)", " ", rest)
    rest = _FILLER.sub(" ", rest)
    return value, re.sub(r"\s+", " ", rest).strip()


_OFFER_ASK = re.compile(r"كويس|حلو|غال[يى]|رخيص|مناسب|معقول|لقط[ةه]|ينفع|اشتري|اشتريه|[اآ]خده|عارض|بيبيع|المحل|التاجر|\bfair\b|\bgood price\b", re.I)
_OFFER_PRICE = re.compile(r"(?:بسعر|بـ|ب)?\s*(\d[\d,٬]*(?:\.\d+)?)\s*(الف|ألف|آلاف|الاف|k)?(?!\s*(?:gb|g\b|جيجا|جيga|tb|تيرا|ram|رام|mp|ميجا|hz|mah|بوصة|انش))\s*(?:ج\.م|جنيه|ج|egp|le)?", re.I)
_OFFER_FILLER = re.compile(r"(?:^|\s)(?:هل|ده|دا|دي|سعر|السعر|عليا|عليه|في|يا|بوت|كده|كدا|ولا|لا|و|انا|أنا|مني|ليا|محل|المحل|التاجر|عارض|عارضين|بيبيعه|بيبيعوه|"
                           r"كويس|حلو|غالي|غالى|رخيص|مناسب|معقول|لقطة|لقطه|ينفع|اشتريه|اشتري|اخده|آخده|بسعر|بـ|ب)(?=\s|$)")


def parse_offer(text: str) -> tuple[float, str] | None:
    """'S26 بـ 45000 كويس؟' / 'المحل عارض عليا A57 ب 17 الف' -> (price, 'S26'): someone offered this price,
    is it good? Needs a question word and a price of at least 1000 (not 256GB or the 57 in A57)."""
    t = (text or "").translate(_DIGITS)
    if not _OFFER_ASK.search(t):
        return None
    best = None
    for m in _OFFER_PRICE.finditer(t):
        v = float(m.group(1).replace(",", "").replace("٬", ""))
        if m.group(2):
            v *= 1000
        if 1000 <= v <= 500000 and (best is None or v > best[0]):
            best = (v, m)
    if best is None:
        return None
    v, m = best
    rest = t[:m.start()] + " " + t[m.end():]
    rest = re.sub(r"[؟?!.,،]", " ", rest)
    rest = _OFFER_FILLER.sub(" ", " " + rest + " ")
    rest = _OFFER_FILLER.sub(" ", rest)
    words = re.sub(r"\s+", " ", rest).strip()
    return (v, words) if len(words) >= 2 else None


# ---------- what people type that isn't a product ----------
_HI = re.compile(r"^(?:ا?هلا|أهلا|اهلين|هاي|هالو|هلو|hi+|hello|hey|السلام عليكم(?: ورحمة الله(?: وبركاته)?)?|سلام(?: عليكم)?|"
                 r"صباح الخير|صباح النور|مساء الخير|مساء النور|ازيك|إزيك|ازيكم|عامل ايه|يا بوت|بوت)"
                 r"(?:\s+(?:يا\s*)?(?:بوت|باشا|معلم|برنس|صاحبي))?\s*[!.؟?😀-🙏]*$", re.I)
_THANKS = re.compile(r"^(?:شكرا|شكراً|شكرًا|متشكر|متشكرين|تسلم|تسلم ايدك|ميرسي|ميرسى|thanks?|thank you|thx|ty|"
                     r"حبيبي|جامد|حلو|تمام|اوك|أوك|ok|okay)(?:\s+(?:يا\s*)?(?:بوت|باشا|معلم|برنس|جدا|اوي|أوي|خالص))*"
                     r"\s*[!.؟?😀-🙏❤️♥]*$", re.I)
_HELP_WORDS = re.compile(r"^(?:help|مساعدة|مساعده|ساعدني|مش فاهم|بتعمل ايه|بتعمل إيه|انت مين|إنت مين|ازاي|إزاي|"
                         r"اعمل ايه|أعمل إيه|الاوامر|الأوامر|اوامر|start)\s*[!.؟?]*$", re.I)
_ASK = re.compile(r"(?:^|\s)(?:بكام|بكم|بكاام|كام|سعر|سعره|سعرها|اسعار|أسعار|السعر|الاسعار|الأسعار|عايز|عاوز|"
                  r"محتاج|ابغى|أبغى|ابغي|نفسي في|هات|هاتلي|وريني|ورّيني|اعرف|أعرف|قولي|قوللي|لو سمحت|من فضلك|"
                  r"please|price of|price|how much(?: is)?)(?=\s|$)", re.I)


def small_talk(text: str) -> str | None:
    """'اهلا' / 'شكرا' / 'مساعدة': 'hi', 'thanks' or 'help'; None when it may be a product."""
    t = (text or "").strip()
    for kind, rx in (("hi", _HI), ("thanks", _THANKS), ("help", _HELP_WORDS)):
        if rx.match(t):
            return kind
    return None


def strip_question(text: str) -> str:
    """'بكام A57؟' -> 'A57', 'عايز سعر ثلاجة توشيبا' -> 'ثلاجة توشيبا'. Empty when nothing is left."""
    t = re.sub(r"[؟?!]+", " ", text or "")
    t = _ASK.sub(" ", " " + t + " ")
    t = _ASK.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def names_something(text: str) -> bool:
    """A name has letters: 'A57', 'S26', 'ثلاجة' do; '-1', '١٢٣', '5000', '...' and 'x' don't."""
    letters = re.findall(r"[^\W\d_]", text or "")
    return len(letters) >= 2 or (len(letters) == 1 and bool(re.search(r"\d", text)))


_BARE_PRICE = re.compile(r"\s*(.*[^\W\d_].*?)\s+([\d٠-٩]{4,6})\s*(?:جنيه|جنيها|ج|egp|le)?\s*")


def bare_budget(text: str) -> str | None:
    """'ثلاجة 20000' -> 'ثلاجة تحت 20000': a round amount after a name, when nothing is called that."""
    m = _BARE_PRICE.fullmatch(text or "")
    if m and int(m.group(2)) >= 1000 and int(m.group(2)) % 500 == 0:
        return f"{m.group(1)} تحت {int(m.group(2))}"
    return None
