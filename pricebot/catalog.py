"""Brands, sections and search words shared by every store.

Stores write the same thing in different ways (سامسونج / Samsung, انفنكس / Infinix,
"Mobile Phones" / "موبايلات"), so everything is normalised here before saving:
- brand  -> one lowercase English key ("samsung")
- section -> one Arabic label ("تلفزيونات"); phones keep the internal value "mobiles"
- search  -> every word of a query also matches its other spellings
"""
from __future__ import annotations

import re

_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

# brand key -> spellings seen in titles (Arabic and English)
BRANDS: dict[str, list[str]] = {
    "samsung": ["samsung", "سامسونج", "سامسونغ", "galaxy", "جالاكسي", "جالكسي"],
    "apple": ["apple", "iphone", "ipad", "macbook", "airpods", "ابل", "أبل", "آبل", "ايفون", "آيفون", "ايباد", "ماك بوك"],
    "xiaomi": ["xiaomi", "redmi", "poco", "شاومي", "شياومي", "ريدمي", "بوكو"],
    "oppo": ["oppo", "اوبو", "أوبو"],
    "realme": ["realme", "ريلمي", "ريل مي"],
    "vivo": ["vivo", "فيفو"],
    "honor": ["honor", "هونر", "اونر", "أونر", "هونور"],
    "huawei": ["huawei", "هواوي"],
    "infinix": ["infinix", "انفينكس", "انفنكس", "إنفينيكس", "انفينيكس", "انفنيكس", "إنفنيكس", "إنفينكس"],
    "tecno": ["tecno", "تكنو", "تيكنو"],
    "itel": ["itel", "ايتل", "آيتل"],
    "nokia": ["nokia", "نوكيا"],
    "motorola": ["motorola", "موتورولا"],
    "oneplus": ["oneplus", "ون بلس", "وان بلس"],
    "google": ["google", "pixel", "جوجل", "بكسل", "بيكسل"],
    "lg": ["lg", "ال جي", "إل جي"],
    "sony": ["sony", "playstation", "سوني", "بلايستيشن", "بلاي ستيشن"],
    "microsoft": ["microsoft", "xbox", "مايكروسوفت", "اكس بوكس"],
    "nintendo": ["nintendo", "نينتندو"],
    "lenovo": ["lenovo", "لينوفو"],
    "hp": ["hp", "اتش بي", "إتش بي"],
    "dell": ["dell", "ديل"],
    "asus": ["asus", "اسوس", "أسوس"],
    "acer": ["acer", "ايسر", "أيسر"],
    "msi": ["msi", "ام اس اي"],
    "toshiba": ["toshiba", "توشيبا"],
    "sharp": ["sharp", "شارب"],
    "tornado": ["tornado", "تورنيدو"],
    "fresh": ["fresh", "فريش"],
    "unionaire": ["unionaire", "يونيون اير", "يونيونير"],
    "carrier": ["carrier", "كاريير"],
    "midea": ["midea", "ميديا"],
    "beko": ["beko", "بيكو"],
    "white point": ["white point", "وايت بوينت"],
    "zanussi": ["zanussi", "زانوسي"],
    "ariston": ["ariston", "اريستون"],
    "kiriazi": ["kiriazi", "كريازي"],
    "philips": ["philips", "فيليبس"],
    "braun": ["braun", "براون"],
    "tefal": ["tefal", "تيفال"],
    "moulinex": ["moulinex", "مولينكس"],
    "kenwood": ["kenwood", "كينوود"],
    "black+decker": ["black+decker", "black & decker", "black and decker", "بلاك اند ديكر"],
    "sokany": ["sokany", "سوكاني"],
    "jbl": ["jbl", "جي بي ال"],
    "anker": ["anker", "انكر"],
    "tcl": ["tcl", "تي سي ال"],
    "hisense": ["hisense", "هايسنس"],
    "canon": ["canon", "كانون"],
    "nikon": ["nikon", "نيكون"],
    "d-link": ["d-link", "dlink", "دي لينك"],
    "tp-link": ["tp-link", "tplink", "تي بي لينك"],
    "garmin": ["garmin", "جارمن"],
    "amazfit": ["amazfit", "امازفيت"],
}
_BRAND_RE = [(key, re.compile(r"(?<![\w؀-ۿ])(" + "|".join(map(re.escape, words)) + r")(?![\w؀-ۿ])", re.I))
             for key, words in BRANDS.items()]


_WEAK_ALIAS = re.compile(r"galaxy|جالاكسي|جالكسي|جلاكسي", re.I)


_VIVOBOOK = re.compile(r"vivo\s*book|فيفو\s*بوك|فيفيفوك|فيفوبوك", re.I)


def normalize_brand(brand: str | None, title: str = "") -> str | None:
    """'سامسونج' / 'Samsung' / a title with Galaxy -> 'samsung'."""
    # Asus's Vivobook laptops: "فيفو بوك" / "Vivobook" in the brand or the title is Asus, never the phone maker Vivo
    if _VIVOBOOK.search(f"{brand or ''} {title or ''}"):
        return "asus"
    if re.search(r"black ?(?:\+|&|_|-|and|&amp;) ?decker|blackdecker|بلاك ?(?:اند|أند|آند|و|&|\+) ?(?:ديكر|ديكور)", brand or title or "", re.I):
        return "black+decker"                     # each store spells it its own way
    for i, text in enumerate((brand or "", title or "")):
        text = text.replace("ى", "ي")          # "شاومى", "ريلمى": the same names
        found = []
        for key, rx in _BRAND_RE:
            # in titles "1.5 HP" is an air conditioner's power, not the brand
            if key == "hp" and i == 1 and not re.match(r"\s*(hp|اتش بي|إتش بي)\b", text, re.I):
                continue
            m = rx.search(text)
            if m:
                # the name written first wins; "Galaxy" alone is weak: "Tecno ... Galaxy Black" is a Tecno
                weak = _WEAK_ALIAS.fullmatch(m.group(0).strip()) is not None
                found.append((weak, m.start(), key))
        if found:
            weak, _, key = min(found)
            if weak and i == 1 and (brand or "").strip():
                return (brand or "").strip().lower()   # "ADIDAS" + "جالاكسي 7" is an Adidas shoe
            return key
    b = (brand or "").strip().lower()
    return b or None


# section label -> words (title or store category). Order matters: first match wins.
SECTIONS: list[tuple[str, list[str]]] = [
    ("إكسسوارات موبايل", ["جراب", "سكرين", "كفر", "اسكرينة", "اسكرين", "حماية شاشة", "screen protector", "case cover",
                          "شاحن", "charger", "كابل", "cable", "باور بانك", "power bank", "حامل موبايل", "شواحن",
                          "إكسسوارات موبايل", "اكسسوارات موبايل", "الشواحن", "battery pack", "smarttag", "سمارت تاج",
                          "airtag", "اير تاج", "باقة الحماية"]),
    ("ساعات ذكية", ["smart watch", "smartwatch", "ساعة ذكية", "ساعه ذكيه", "galaxy watch", "apple watch", "smart band",
                    "سوار ذكي", "wearables", "الساعات الذكية", "ساعات ذكية", "ساعة ابل", "ساعة آبل", "ساعه ابل",
                    "ساعة سامسونج", "ساعة هواوي", "ساعة شاومي", "ساعة هونر", "ساعة اوبو", "امازفيت", "amazfit",
                    "whoop", "ووب", "متعقبات اللياقة", "أجهزة تتبع اللياقة", "تتبع اللياقة", "garmin", "جارمن",
                    "واتش فيت", "watch fit", "trackfit"]),
    ("سماعات وصوتيات", ["سماعة", "سماعات", "headphone", "earbuds", "earphone", "airpods", "speaker", "مكبر صوت",
                        "ساوند بار", "soundbar", "audio", "ساوند كور", "ساوندكور", "soundcore", "فري بادز", "freebuds",
                        "بادز", "buds", "ايربودز", "إيربودز", "مكبرات الصوت", "freelace", "سبيكر", "speaker"]),
    ("تابلت", ["tablet", "تابلت", "ipad", "ايباد", "اي باد", "اى باد", "galaxy tab", "tab s", "tab a", "e-reader", "جهاز لوحي", "ميت باد", "ميتباد",
               "matepad", "ريدمي باد", "redmi pad", "شاومي باد", "xiaomi pad", "هونر باد", "honor pad", "lenovo tab", "لينوفو تاب",
               "تاب "]),
    ("لابتوب وكمبيوتر", ["laptop", "لابتوب", "لاب توب", "notebook", "ssd", "nvme", "hard disk", "hard drive", "هارد",
                          "datatraveler", "flash drive", "فلاشة", "فلاش ميموري", "intel core", "ryzen", "رايزن", "معالج انتل", "معالج ايه ام دي",
                          "motherboard", "ماذربورد", "مازربورد", "power supply", "باور سبلاي", "ddr4", "ddr5", "thermal paste",
                          "معجون حراري", "cpu cooler", "case fan", "western digital", "seagate", "kingston", "macbook", "ماك بوك", "ماكبوك", "imac", "آي ماك", "كمبيوتر", "desktop", "all-in-one",
                          "computing", "computers", "laptops", "كارت شاشة", "كارت شاشه", "شاشة ديل", "شاشة اتش بي", "شاشة لينوفو", "شاشة اسوس", "شاشة ايسر",
                          "شاشة بينكيو", "شاشة ام اس اي", "شاشة جيجابايت", "شاشة aoc", "شاشة فيوسونيك", "شاشة ألعاب",
                          "شاشة العاب", "شاشة جيمنج", "شاشة جيمينج", "gaming monitor", "graphics card", "rtx", "gpu",
                          "شنطة لاب توب", "شنطه لاب توب", "حقيبة لاب توب", "حقيبة ظهر لاب توب", "شنطة ظهر للاب توب",
                          "حافظة لاب توب", "laptop bag", "laptop backpack", "gaming laptop", "لاب توب جيمنج", "شاشة كمبيوتر", "monitor", "طابعة", "printer",
                          "كيبورد", "keyboard", "ماوس", "mouse", "هارد", "ssd", "فلاشة", "راوتر", "router",
                          "واي فاي", "wifi", "wi-fi", "اكسس بوينت", "access point", "mesh", "سويتش شبكة",
                          "كارت شبكة", "ups", "محول usb", "hdmi", "usb-c", "محطة ارساء", "docking", "hub",
                          "باركود", "routers", "networking", "computer accessories"]),
    ("ألعاب وبلايستيشن", ["playstation", "بلايستيشن", "بلاي ستيشن", "ps5", "ps4", "xbox", "nintendo",
                          "دراع", "العاب فيديو", "ألعاب فيديو", "video game", "ذراع تحكم", "dualsense", "controller", "video games", "consoles"]),
    ("تلفزيونات", ["تلفزيون", "تليفزيون", "شاشة سمارت", "شاشه سمارت", "smart tv", " tv ", "television", "tv-video",
                   "tvs", "led tv", "qled", "oled", "بوصة", "بوصه", "شاشة ال اي دي", "projector", "بروجكتور"]),
    ("تكييفات ومراوح", ["تكييف", "مكيف", "air conditioner", "split ac", "climate", "air-conditioners",
                        "مبرد هواء", "air cooler", "مروحة", "مروحه", "fan", "دفاية", "دفايه"]),
    ("ثلاجات وديب فريزر", ["ثلاجة", "ثلاجه", "refrigerator", "fridge", "ديب فريزر", "freezer", "مبرد مياه",
                           "كولدير", "water dispenser"]),
    ("غسالات", ["غسالة", "غساله", "washing machine", "washer", "مجفف", "dryer", "dishwasher", "غسالة اطباق"]),
    ("بوتاجازات وأفران", ["بوتاجاز", "بوتجاز", "cooker", "فرن", "oven", "ميكروويف", "microwave", "سخان",
                          "heater", "شفاط", "hood", "مسطح", "hob"]),
    ("أجهزة مطبخ صغيرة", ["قلاية", "air fryer", "خلاط", "blender", "كبة", "chopper", "محضرة", "food processor",
                          "كاتل", "غلاية", "kettle", "ماكينة قهوة", "مكبس قهوة", "ماكينة تحضير قهوة", "مطحنة قهوة", "ماكينة اسبريسو", "ماكينة إسبريسو", "coffee maker", "coffee machine", "عجان", "mixer", "توستر", "toaster",
                          "مكواة", "iron", "kitchen appliances", "اير فراير", "ايرفراير", "مقلاة هوائية",
                          "هاند بلندر", "مفرمة", "مضرب", "محضر طعام", "معالج طعام", "عصارة", "juicer",
                          "حلة ضغط", "حله ضغط", "pressure cooker", "صانعة قهوة", "اسبريسو", "إسبريسو", "آلة صنع القهوة", "آلة القهوة", "espresso", "ساندوتش",
                          "air fryer", "kitchen", "small home appliances"]),
    ("مكانس وتنظيف", ["مكنسة", "مكنسه", "vacuum", "مكنسة روبوت"]),
    ("عناية شخصية", ["ماكينة حلاقة", "shaver", "trimmer", "مزيل شعر", "epilator", "سشوار", "hair dryer",
                     "مكواة شعر", "straightener", "تصفيف الشعر", "مصفف شعر", "فرد الشعر", "عطر", "perfume", "personal care", "health-beauty"]),
    ("كاميرات", ["camera", "كاميرا", "lens", "عدسة", "drone", "درون", "gopro", "جرس باب", "ميكروفون",
                 "microphone"]),
    ("رياضة وألعاب أطفال", ["لعبة", "العاب اطفال", "toys", "مكعبات", "دراجة", "عجلة", "تمارين", "fitness",
                            "sports", "dumbbell", "دمبل", "سكوتر", "اسكوتر", "مشاية كهربائية", "treadmill", "scooter", "السكوترات", "sports equipment", "toys games", "strollers gear", "nursery"]),
    ("عربيات وموتوسيكلات", ["سيارة", "سياره", "عربية", "automobile", "car ", "motorcycle", "موتوسيكل", "اطار", "إطار", "منفاخ",
                            "كاوتش", "زيت موتور", "زيت محرك", "20w-50", "10w-40", "5w-30", "حصائر أرضية", "engine oil", "motor oil", "car electronics accessories"]),
    ("تجميل وعناية", ["شامبو", "بلسم", "جل استحمام", "شاور جل", "شاور جيل", "جيل استحمام", "مسكرة", "ماسكرا",
                      "كونتور", "لون شعر", "صبغة شعر", "مزيل العرق", "معجون الاسنان", "معجون الأسنان", "أظافر",
                      "اظافر", "مناكير", "روج", "احمر شفاه", "أحمر شفاه", "مرطب", "كريم", "لوشن", "صابون", "مكياج", "makeup",
                      "مزيل عرق", "ديودرنت", "زيت شعر", "سيروم", "واقي شمس", "معجون اسنان", "فرشاة اسنان",
                      "حفاضات", "حفاضه", "بامبرز", "pampers", "diapers", "feeding nursing", "baby food", "health beauty", "beauty", "skin care", "hair care",
                      "oral care", "fragrances", "baby care", "health medical", "perfumes", "hair oil"]),
    ("سوبرماركت ومنظفات", ["زيت", "زيوت", "سكر", "ارز", "أرز", "مكرونة", "مكرونه", "شاي", "قهوة", "نسكافيه", "بن ",
                           "لبن", "حليب", "جبن", "جبنه", "تونة", "تونه", "مياه معدنية", "عصير", "مشروب", "بسكويت",
                           "شيكولاتة", "شوكولاتة", "شيبسي", "عسل", "مربى", "كبسولات قهوة", "كبسولات", "رايب", "زبادي", "مياه", "كلوريل", "صلصة", "كاتشب", "مايونيز", "تمر", "بقوليات", "عدس", "فول",
                           "مناديل", "ورق تواليت", "مسحوق", "منظف", "منعم", "كلور", "مطهر", "سائل غسيل",
                           "اكياس قمامة", "معطر", "food cupboard", "beverages", "groceries", "grocery", "laundry",
                           "household cleaning", "snacks", "breakfast", "dairy", "canned", "tissue", "detergent", "drinks",
                           "coffee", "tea", "juice", "chocolate", "biscuits", "rice", "pasta", "sugar", "honey"]),
    ("أدوات منزلية ومفروشات", ["مرتبة", "مرتبه", "مخدة", "ملاية", "مفرش", "حلل", "حلة", "طقم حلل", "كسرولة", "مقلاية", "صينية", "طقم عشاء", "ستائر", "ستارة", "اطباق", "كوب",
                                "ترمس", "home", "kitchen dining", "bedding", "furniture", "كرسي", "مكتب خشب", "دولاب", "ديكور", "decor", "سجادة",
                                "ستارة", "اضاءة", "لمبة", "lighting", "حمام", "bath", "storage organization"]),
    ("ملابس وأحذية", ["حذاء", "كوتشي", "شوز", "جوارب", "شراب", "سويت شيرت", "تيشيرت", "بنطلون", "جاكيت",
                      "jacket", "shoes", "sneakers", "fashion", "شنطة", "شنطه", "bag", "men fashion", "women fashion",
                      "travel luggage", "clothing", "mens watches", "womens watches", "شنط سفر", "luggage"]),
    ("كتب ومكتب", ["كتاب", "رواية", "book", "books", "قلم", "أقلام", "اقلام", "كشكول", "دفتر", "office products", "stationery",
                   "school", "arts crafts", "office electronics", "musical instruments", "آلة موسيقية"]),
    ("حيوانات أليفة", ["قطط", "قطة", "كلاب", "كلب", "pet ", "pets", "cat food", "dog food"]),
]


def _section_pattern(words: list[str]) -> re.Pattern:
    parts = []
    for w in words:
        w = w.strip().lower()
        if w.isascii():   # English: whole words only ("fan" is not "fantastic", "ups" is not "cups")
            parts.append(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])")
        elif " " in w or len(w) > 5:
            parts.append(re.escape(w))   # phrases and long words are specific enough as they are
        elif len(w) <= 2:   # "بن": only the word itself ("للبنات" is not coffee)
            parts.append(r"(?<![\u0621-\u064a])(?:ال)?" + re.escape(w) + r"(?![\u0621-\u064a])")
        else:
            # short Arabic words: a whole word, with ال / و / ب / ل in front and plural or feminine endings,
            # so "أرز" isn't "أرزوم", "زيت" isn't "زيتوني" and "فول" isn't "فولت"
            stem = re.escape(w[:-1]) + "[ةه]" if w[-1] in "ةه" else re.escape(w)
            parts.append(r"(?<![\u0621-\u064a])(?:وال|بال|لل|ال|و|ب|ل)?" + stem +
                         r"(?:ات|ين|ون|ان|ها|ة|ه)?(?![\u0621-\u064a])")
    return re.compile("|".join(parts))


_SECTION_RES = [(label, _section_pattern(words)) for label, words in SECTIONS]


PARTS_SECTION = "قطع غيار وحوامل"


_WEIGHT = re.compile(r"\d\s*(?:g|gm|gms|gr|grams?|kg|ml|l|ltr|liters?|litres?|oz|جم|جرام|كجم|كيلو|مل|لتر)(?![a-z])", re.I)
_PACK_WORD = re.compile(r"(?<![a-z])(?:bags?|pouch(?:es)?|sachets?|packs?|cans?|jars?|bottles?|tins?|boxes|box|cartons?)(?![a-z])"
                        r"|(?<![\u0600-\u06ff])(?:كيس|أكياس|اكياس|عبوة|عبوه|علبة|علبه|برطمان|زجاجة|زجاجه)(?![\u0600-\u06ff])", re.I)


def drop_packaging(title: str) -> str:
    """'KIMBO Intenso 250 GM - Bag' is coffee in a bag: with a weight or volume in the title, bag / pack /
    jar / bottle describe the packaging, not the product."""
    m = _WEIGHT.search(title or "")
    if not m:                    # "Water Bottle, 0.65L" / "Duffel Bag 30L": the thing itself, before its size
        return title or ""
    return title[:m.end()] + _PACK_WORD.sub(" ", title[m.end():])


def section_for(title: str, store_category: str | None = None) -> str | None:
    """The section whose word comes first in the title ("فرن غاز ... 2 مروحة" is an oven, not a fan);
    the store's own category only when the title names none."""
    label = _first_section(f" {drop_packaging(title).lower()} ")
    if label is None and store_category:
        label = _first_section(f" {store_category.lower().replace('-', ' ')} ")
    if label is None:
        return PARTS_SECTION if is_part(title) else None
    if label != "إكسسوارات موبايل" and is_part(title):
        return PARTS_SECTION
    return label


# words that decide the section wherever they are: "لعبة ... - بلاي ستيشن 5" is a game, not a toy,
# "شنطة ظهر للاب توب" and "Gaming Laptop" belong with laptops
_STRONG = [
    ("ألعاب وبلايستيشن", re.compile(r"(?<![a-z0-9])(ps[345]|playstation|xbox|nintendo)(?![a-z0-9])|بلاي ?ستيشن|نينتندو")),
    ("رياضة وألعاب أطفال", re.compile(r"لعب[ةه] (?:سيار|عربي)|سيار[ةه] لعب[ةه]|(?:لعب[ةه]|سيار[ةه]|عربي[ةه]).{0,40}للأطفال|toy car")),
]


def _first_section(text: str) -> str | None:
    for label, rx in _STRONG:
        if rx.search(text):
            return label
    best = None
    for order, (label, rx) in enumerate(_SECTION_RES):
        m = rx.search(text)
        # first in the title wins; at the same place the longer phrase ("ماكينة تحضير قهوة" over "قهوة")
        if m and (best is None or (m.start(), -len(m.group(0)), order) < best[:3]):
            best = (m.start(), -len(m.group(0)), order, label)
    return best[3] if best else None


SECTION_NAMES = ["موبايلات"] + [s for s, _ in SECTIONS] + ["قطع غيار وحوامل"]
SECTION_ALIASES = {"موبايل": "mobiles", "موبايلات": "mobiles", "تليفونات": "mobiles", "phones": "mobiles"}


def find_section(word: str) -> str | None:
    """'لابتوب' -> 'لابتوب وكمبيوتر', 'موبايلات' -> 'mobiles'."""
    w = (word or "").strip().lower()
    if not w:
        return None
    if w in SECTION_ALIASES:
        return SECTION_ALIASES[w]
    for label, words in SECTIONS:
        if w in label or any(w == x.strip() for x in words):
            return label
    return None


# ---------- search ----------
_TOKEN = re.compile(r"[\w؀-ۿ+]+")
_AR_NORMAL = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"})


def normalize_text(text: str) -> str:
    return (text or "").lower().translate(_AR_DIGITS).translate(_AR_NORMAL)


_LETTER_NAMES = {"ايه": "a", "اي": "a", "اس": "s", "ام": "m", "زد": "z", "اكس": "x"}


_PLACED = re.compile(r"\x00(\d+)\x00|\x01(\d+)\x01|([\w\u0600-\u06ff+]+)")


def query_terms(query: str) -> list[set[str]]:
    """'سامسونج A55 256' -> [{'samsung','سامسونج',...}, {'a55'}, {'256'}]: every group must match.
    Spellings, translations and sizes with their units come from spellings.py."""
    from .spellings import Alts, sizes, split_glued, things
    terms = []
    text = " " + " ".join(split_glued(normalize_text(query)).split()) + " "
    # FE first: in "اس 26 اف اي 512" the "اي 512" is not an A512
    if re.search(r"(?<!\S)اف\s?اي(?!\S)", text):
        terms.append({"fe", "اف اي", "افاي"})
        text = re.sub(r"(?<!\S)اف\s?اي(?!\S)", " ", text)
    # a model letter said in Arabic, then its number: "اي 57" = A57, "اس 26" = S26, "اف اي" = FE (any spelling)
    text = re.sub(r"(?<!\S)ام اس اي(?!\S)", "msi", text)      # its last letter and "13 inch" aren't an A13
    for m in list(re.finditer(r"(?<!\S)(ايه|اي|اس|ام|زد|اكس)\s*(\d{1,3})(?!\.?\d)", text)):
        ar, num = m.group(1), m.group(2)
        lat = _LETTER_NAMES[ar]
        terms.append({lat + num, ar + num, f"{ar} {num}"} | ({"اي" + num, f"اي {num}"} if lat == "a" else set()))
    text = re.sub(r"(?<!\S)(ايه|اي|اس|ام|زد|اكس)\s*\d{1,3}(?!\.?\d)", " ", text)
    text = re.sub(r"(?<!\S)([asmfzx]) (\d{1,3})(?![\d.])", r"\1\2", text)            # "s 26" = S26
    # "ريدمي 15 سي" = 15C, "رينو 15 اف" = 15F: glued to the number, or the letter said in Arabic
    text = re.sub(r"(?<![\d.])(\d{1,2}) ?(سي|اف)(?![\u0621-\u064a])",
                  lambda m: m.group(1) + {"سي": "c", "اف": "f"}[m.group(2)], text)
    size, text = sizes(text)                      # sizes first: the "hp" of "1.5 hp" isn't the brand
    found, text = things(text)
    for place, sized, tok in _PLACED.findall(text):
        if place:
            terms.append(found[int(place)])
        elif sized:
            terms.append(size[int(sized)])
        elif len(tok) >= 2 or tok.isdigit():
            group = {tok}
            if m := re.fullmatch(r"(\d{1,2})([cf])", tok):
                group |= {f"{m.group(1)} {w}" for w in {"c": ("c", "سي"), "f": ("f", "اف")}[m.group(2)]}
                group |= {m.group(1) + w for w in {"c": ("سي",), "f": ("اف",)}[m.group(2)]}
            if m := re.fullmatch(r"([asmz])(\d{2})", tok):      # "s22" in a title that says "اس 22" / "إس 22"
                group |= {f"{ar}{gap}{m.group(2)}" for ar, lat in _LETTER_NAMES.items() if lat == m.group(1) for gap in ("", " ")}
            last = terms[-1] if terms else None
            if tok.isdigit() and last and not any(w.isdigit() for w in last):
                group |= {w + tok for w in last if " " not in w}      # "فولد 8" also finds "Fold8"
            terms.append(group)
    return terms


_UNITS = r"(?:kg|l|ml|w|hz|mah|mm|cm|inch|in|tb)?"
_UNITS_GB = r"(?:kg|l|ml|w|hz|mah|mm|cm|inch|in|tb|gb)?"


# a name that begins another word: "سوني" (Sony) in "سونيكس", "الجي" (LG) in "الجيل", "ميديا" (Midea) in "ميديا تك"
_NOT_NEXT = {"سوني": "(?!كس)", "الجي": r"(?![\u0621-\u064a])", "ال جي": r"(?![\u0621-\u064a])", "ميديا": "(?! ?تك)"}


def _has(t: str, alt: str, bound: bool = False) -> bool:
    if alt.isdigit():
        # numbers are whole numbers: "55" is not the "55" inside "g55c" or "1550". A unit written against it is
        # fine: "512" is in "512GB" (Alsheikh, XPRS, Kimo... write it so). Small GB numbers are RAM, not what
        # "iphone 16" or "fold 8" asks for, so "16gb" and "8gb" don't count.
        units = _UNITS_GB if int(alt) >= 32 else _UNITS
        if 40 <= int(alt) <= 98 and alt != "64":       # a screen: "55/65 بوصة" costs that of the 55, "حامل حتى 43" is a mount's
            alt = r"(?<!\d/)(?<!\d / )(?<!حتي )" + alt
        return re.search(r"(?<![0-9a-z])" + alt + units + r"(?![0-9a-z])", t) is not None
    if "&" in alt and " & " not in alt:
        return all(_has(t, part, bound) for part in alt.split("&"))
    if alt not in t:
        return False
    if bound and alt.isascii():      # the dictionary's words start a word: "iron" isn't in "environment"
        end = r"(?![a-z])" if len(alt) <= 4 else ""
        if alt[-1].isdigit():         # "ps4" isn't the scale "PS470"
            end = r"(?!\d)"
        return re.search(r"(?<![a-z])" + re.escape(alt) + (r"s?" if end and not alt[-1].isdigit() else "") + end, t) is not None
    if bound and len(alt) == 4 and " " not in alt:      # "كاتل" (a kettle) isn't in "ديكاتلون" (Decathlon)
        return re.search(r"(?<![\u0621-\u064a])(?:وال|بال|لل|ال|و|ب|ل)?" + re.escape(alt) + _NOT_NEXT.get(alt, ""), t) is not None
    if alt in _NOT_NEXT:
        return re.search(r"(?<![\u0621-\u064a])(?:وال|بال|لل|ال|و|ب|ل)?" + re.escape(alt) + _NOT_NEXT[alt], t) is not None
    if " " in alt:      # a brand of several words: as a phrase. "اس 11" (S11) isn't in "مقاس 11", nor "اي 11" in "اي 110"
        if re.match(r"[\u0621-\u064a]{1,3} ?\d", alt):
            return re.search(r"(?<![\u0621-\u064a])" + re.escape(alt) + r"(?!\d)", t) is not None
        return not alt[-1].isdigit() or re.search(re.escape(alt) + r"(?!\d)", t) is not None      # "ايفون 20" isn't in "ايفون 2025"
    if len(alt) <= 3:   # short words are whole words: "ديل" (Dell) is not inside "موديل", "lg" not in "lgbt"
        if alt.isascii():
            end = r"(?:\d{3,5})?" if alt in ("ax", "be", "ac") else ""       # Wi-Fi speeds: "ax" is in "AX3000"
            return re.search(r"(?<![0-9a-z])" + re.escape(alt) + end + r"(?![0-9a-z])", t) is not None
        return re.search(r"(?<![\u0621-\u064a])(?:ال|و)?" + re.escape(alt) + r"(?![\u0621-\u064a])", t) is not None
    return True


def _group_in(t: str, group: set[str]) -> bool:
    rx = getattr(group, "rx", None)
    if rx is not None:
        return rx.search(t) is not None
    bound = getattr(group, "bound", False)
    return any(_has(t, alt, bound) for alt in group)


def matches(title: str, terms: list[set[str]], norm: str | None = None) -> bool:
    """norm: the title already normalized (the products table keeps it), to skip doing it again."""
    t = norm if norm is not None else normalize_text(title)
    return all(_group_in(t, group) for group in terms)


# parts and add-ons that share the name of what they fit ("رف ثلاجة توشيبا", "حامل شاشة 55 بوصة")
PARTS = re.compile(r"^\W*(?:[a-z]+\s+){0,2}(?:طقم\s+)?(رف|رفوف|طقم رفوف|حامل|ستاند|قاعدة|ريموت|جراب|كفر|غطاء|واقي(?! شمس)|اسكرينة|لاصق|فلتر|"
                   r"قطعة غيار|قطع غيار|كابل|وصلة|شاحن|خرطوم|سلة|درج|جوان|موتور|مروحة تبريد|ترابيزة|تربيزه|طاولة|"
                   r"سوار ساعة|سوار ساعه|استيك|حزام ساعة|mount|bracket|(?<!with )remote(?! (?:wall|stand|ceiling|desk|table|floor|fan|car))|cover|case|filter|shelf|stand(?! (?:electric )?(?:fan|mixer|blender))|holder|strap|band for)\b",
                   re.I)


def is_part(title: str, norm: str | None = None) -> bool:
    return PARTS.search(norm if norm is not None else normalize_text(title)) is not None


PHONE_BRANDS = {"samsung", "apple", "xiaomi", "oppo", "realme", "vivo", "honor", "huawei", "infinix", "tecno",
                "nokia", "motorola", "poco", "itel", "oneplus", "google", "zte", "nothing"}
_STORAGE = re.compile(r"\d{2,4}\s*(gb|tb|جيجا|جيجابايت|جيجا بايت|تيرا)", re.I)
_NOT_PHONE = re.compile(r"ipad|اي باد|اى باد|ايباد|tab\b|تاب\b|تابلت|tablet|watch|ساعة|ساعه|buds|سماع|laptop|لابتوب|"
                        r"book|كمبيوتر|جراب|كفر|شاحن|كابل|ذراع|حامل|اسكرين|واقي|بطاقة ذاكرة|ميموري|memory|فلاشة|"
                        r"هارد|ssd|راوتر|router|tv|تلفزيون|شاشة|شاشه|pad\b|باد\b|ماك\b|\bmac\b|imac|mac mini|"
                        r"ميكروفون|microphone|سكوتر|scooter|طابعة|printer", re.I)

# a phone's title starts with the phone; an accessory's starts with what it is ("ميكروفون لافالير لأجهزة آيفون")
_ACCESSORY_FIRST = re.compile(r"^\W*(?:\w+\s+)?(?:ميكروفون|مايك|شاحن|جراب|كفر|سماعة|سماعه|كابل|وصلة|حامل|ستاند|"
                              r"اسكرينة|اسكرين|لاصقة|لاصق|واقي|باور بانك|بطارية خارجية|ساعة|ساعه|سوار|قلم|"
                              r"microphone|mic|charger|case|cover|cable|earbuds|headphones?|power ?bank|"
                              r"screen protector|holder|stand|smart ?watch|watch|band)\b", re.I)


_COMPUTER = re.compile(r"ماك\b|\bmac\b|imac|macbook|ماك بوك|ماكبوك|آي ماك", re.I)


# "iPhone 18 Pro Silicone Case with MagSafe": what it is ends the name, before any gift ("... 256GB with Free Buds")
_GIFT = re.compile(r"\bwith\b|\bfree\b|\bfor\b|\+|\bgift|هدي|(?<![\u0600-\u06ff])مع(?![\u0600-\u06ff])", re.I)
_ADD_ON = re.compile(r"(?<![a-z])(?:case|cover|folio|protector|strap|charger|cable|dock|buds|earbuds|lens|housing)(?![a-z])|"
                     r"(?<![\u0600-\u06ff])(?:بادز|ايربودز)(?![\u0600-\u06ff])", re.I)
# filed with phones by a store, or named after them, and never one
_NEVER_PHONE = re.compile(r"(?<![\u0600-\u06ff])(?:لهاتف|لهواتف|لموبايل|لأجهزة|لاجهزة)(?![\u0600-\u06ff])|بديلة|"
                          r"panzer ?glass|قطع غيار|زجاج(?:ي)? خلفي|مجموعة حماية|مجموعه حمايه|مجموعة متعددة الوظائف|كاسبرسكي|kaspersky|(?:بطاقة|كارت) موبايل|"
                          r"موبايل ليجند|mobile legends|(?:تليفون|هاتف|تلفون) (?:أرضي|ارضي|لاسلكي)|cordless phone|"
                          r"واي فاي موبايل|mobile wifi|^\W*(?:شنطة|شنطه|حقيبة|هارد|خلاط|تانك|فلتر|ساعة|ساعه)", re.I)


# other things stores file with their phones; before any gift, so "+ Watch 5 free" is still a phone
_OTHER_THING = re.compile(r"ميكروفون|microphone|راوتر|(?<![a-z])router|smart speaker|nest mini|خلاط|شنط[ةه]|"
                          r"(?:واتش|watch) ?\d|^\W*(?:\w+\s+)?كاميرا|شاشة تعمل باللمس محمولة|(?<![a-z])(?:holder|adapt[eo]r)(?![a-z])", re.I)


def is_accessory_title(title: str) -> bool:
    """Not a phone, even when a store lists it with phones: an accessory, a Mac, a landline, a program."""
    t = title or ""
    if _ACCESSORY_FIRST.search(t) or _COMPUTER.search(t) or _NEVER_PHONE.search(t):
        return True
    name = _GIFT.split(t, maxsplit=1)[0]
    size = min((m.start() for m in (_STORAGE.search(name), _RAM_STORAGE.search(name)) if m), default=len(name))
    if _OTHER_THING.search(name[:size]):              # what follows the size is a gift: "256GB (واتش 5)"
        return True
    return bool(_ADD_ON.search(_GIFT.split(t, maxsplit=1)[0])) and not _STORAGE.search(t) and not _RAM_STORAGE.search(t)


# "(8/256)", "6+128 جيجا", "12 * 512", "256/8+8": RAM and storage without a unit
_RAM_STORAGE = re.compile(r"(?<![\d./+-])(?:\d{1,2}\s*(?:gb)?\s*[/+*x-]\s*(?:64|128|256|512)|(?:64|128|256|512)\s*/\s*\d{1,2})(?![\d.])", re.I)
_PHONE_WORD = re.compile(r"smart\s?phone|mobile phone|هاتف|موبايل|بشريحتين|ثنائي الشريحة|شريحتين|dual sim", re.I)
# makers whose cheapest phone costs well over this: a "Galaxy Note10 Plus" for 100 is a cover
_SMART_BRANDS = {"samsung", "apple", "xiaomi", "oppo", "realme", "vivo", "honor", "huawei", "infinix", "tecno", "google"}


def too_cheap_for_a_phone(brand: str | None, price: float) -> bool:
    return (brand or "") in _SMART_BRANDS and price < 500


def looks_like_brand_phone(brand: str | None, title: str, price: float) -> bool:
    """A phone a store didn't label: a phone maker's name, a storage size, and none of the other things they make."""
    if (brand or "") not in PHONE_BRANDS or price < 1500:
        return False
    head = _GIFT.split(title, maxsplit=1)[0]                 # "... (6/128) - Black + Honor X7e Earbuds": a phone
    if is_accessory_title(title) or _NOT_PHONE.search(head):
        return False
    if _STORAGE.search(title) and not _NOT_PHONE.search(title):
        return True
    from .verify import model_key
    key = model_key(brand, title)
    if not key or key.split("|")[0] != brand and brand != "xiaomi":
        return False
    # "Vivo Y31D 4G Smart Phone (8/256)", or the bare name: "Tecno Spark Go 3", "Infinix Note 60 Pro"
    return bool(_RAM_STORAGE.search(head)) or bool(_PHONE_WORD.search(head)) or \
        (price >= 4000 and len(title.split()) <= 6 and not re.search(r"[\u0600-\u06ff]", title)
         and re.search(r"(?<![a-z])(note|spark|smart|hot|camon|pova|nova|reno|poco|redmi|gt|honor|galaxy|iphone|pura|mate|find|magic|edge|pixel)"
                       r"\s*(?:go|edge|air|[a-z]?\d)", title, re.I) is not None)


# words stores pad titles with that say nothing about which product it is
_TITLE_NOISE = re.compile(
    r"\(?\s*(?:nano\s*sim\s*\+\s*esim|dual\s*sim|single\s*sim|مع\s+esim|\+?\s*esim|ثنائي[ةه]?\s+الشريحة|"
    r"شريحتين|يدعم\s+فيس\s*تايم|with\s+facetime|بضمان\s+محلي(?:\s+apple)?|ضمان\s+محلي|ضمان\s+الوكيل|"
    r"international\s+version|النسخة\s+الدولية|هاتف\s+ذكي|smartphone)\s*\)?", re.I)


def short_title(title: str, limit: int = 80) -> str:
    """The title without filler ("Dual SIM", "يدعم فيس تايم", "ضمان محلي"...), cut at a word, with … if cut."""
    t = _TITLE_NOISE.sub(" ", title or "")
    t = re.sub(r"\(\s*[,،\-/]*\s*\)", " ", t)                       # brackets left empty
    t = re.sub(r"\s*([-–|/،,])(?:\s*[-–|/،,])+\s*", r" \1 ", t)    # "- -" left behind
    t = re.sub(r"\s+", " ", t).strip(" -–|/،,")
    if not t:
        t = (title or "").strip()
    if len(t) <= limit:
        return t
    cut = t[:limit].rsplit(" ", 1)[0].rstrip(" -–|/،,")
    return (cut if len(cut) >= limit * 0.6 else t[:limit]) + "…"


_TABLET = re.compile(r"(?<![a-z])(tab|ipad|matepad|tablet|pad)(?![a-z])|(?<![\u0600-\u06ff])(تاب|تابلت|ايباد|آيباد|"
                     r"باد|ماتباد)(?![\u0600-\u06ff])|ميت ?باد|جهاز لوحي|اللوحي", re.I)


def is_tablet_title(title: str) -> bool:
    """"Galaxy Tab S10 FE", "ريدمي باد 2", "شاومي اللوحي": a tablet, even when the store files it with phones."""
    head = re.split(r"متوافق|compatible|يناسب|for ", title or "", maxsplit=1, flags=re.I)[0][:45]
    return bool(_TABLET.search(head))           # the product's own name, not "works with a tablet"
