"""'Philips MG5730 Series 5000' says nothing to most people: a short Arabic word for what the thing is
('ماكينة حلاقة وتشذيب', 'كيبورد', 'قلاية هوائية'), shown under English product names.

The head noun of an English title is usually the LAST product word before ' for ', ' with ', ' - ', ','
('Washing Machine Feet Pads - Set of 4' is pads, not a washing machine), so that one wins."""
from __future__ import annotations

import re

# (English words, Arabic). Longer phrases are listed before the words inside them.
_NOUNS: list[tuple[str, str]] = [
    ("blood pressure monitor|sphygmomanometer", "جهاز ضغط"), ("thermometer", "ترمومتر"), ("glucometer|glucose meter", "جهاز سكر"),
    ("wax heater|wax warmer|depilatory wax|wax", "جهاز شمع لإزالة الشعر"),
    ("blackhead|pore (?:remover|cleaner|vacuum)|acne cleaner|facial cleanser|face cleansing brush", "جهاز تنظيف بشرة"),
    ("laptop memory|sodimm|memory ram|ram memory|ddr[345] ram", "رامات"),
    ("laptop (?:stand|holder)|phone (?:stand|holder)|stand|holder|mount", "حامل"),
    ("coffee filter|filter paper|drip coffee bags?", "فلتر قهوة"),
    ("table ?cover|tablecloth|table cloth", "مفرش ترابيزة"), ("key ?fob(?: cover)?|key cover|key case", "جراب مفتاح عربية"),
    ("jar|canister|storage box|organizer", "برطمان / علبة تخزين"),
    ("tank top|crop top|sleeveless top", "توب / بادي"), ("top", "توب / بادي"),
    ("ring light", "رينج لايت"), ("necklace|bracelet|earrings?|anklet|pendant|jewelry|jewellery", "إكسسوار (سلسلة / حلق / انسيال)"),
    ("bowls?|plates?|dinner set|mugs?|cups?|glasses set", "أطباق / مج"), ("scoop|spatula|ladle|spoons?|forks?|whisk", "أدوات مطبخ"),
    ("action figure|vinyl figure|figurine|figure", "مجسم / فيجر"),
    # personal care
    ("multigroom|multi-groom|beard trimmer|hair trimmer|body groomer|grooming kit|trimmer|clipper", "ماكينة حلاقة وتشذيب"),
    ("shaver|razor", "ماكينة حلاقة"),
    ("nail clippers?|toenail clippers?", "قصافة ضوافر"),
    ("epilator", "ماكينة إزالة شعر"),
    ("ipl", "جهاز إزالة شعر بالليزر"),
    ("hair dryer|hairdryer|blow dryer", "سشوار"),
    ("hair straightener|straightener|flat iron", "مكواة شعر"),
    ("curling iron|hair curler|curler", "مكواة تمويج شعر"),
    ("hot air brush|hair styler|air styler", "فرشاة تصفيف شعر"),
    ("electric toothbrush|toothbrush", "فرشاة أسنان"),
    ("water flosser|oral irrigator", "جهاز تنظيف أسنان بالمياه"),
    ("perfume|eau de parfum|eau de toilette|parfum|cologne|body mist", "برفان"),
    ("deodorant|antiperspirant", "مزيل عرق"),
    ("shampoo", "شامبو"), ("conditioner", "بلسم"), ("hair oil|hair serum|serum", "سيروم"),
    ("sunscreen|sunblock|spf", "واقي شمس"), ("moisturi[sz]er|moisturizing cream|face cream|body lotion|lotion", "كريم مرطب"),
    ("lipstick|lip gloss", "روج"), ("mascara", "ماسكارا"), ("foundation", "كريم أساس"), ("eyeliner", "آيلاينر"),
    ("scale|bathroom scale|weighing scale", "ميزان"),
    ("feet pads|anti-vibration pads|furniture pads|pads?", "قواعد / وسادات"),
    # kitchen
    ("air fryer|airfryer", "قلاية هوائية"), ("deep fryer|fryer", "قلاية"),
    ("espresso machine|coffee machine|coffee maker|espresso maker", "ماكينة قهوة"),
    ("coffee grinder|grinder", "مطحنة"), ("blender|smoothie maker", "خلاط"), ("juicer|juice extractor", "عصارة"),
    ("food processor|kitchen machine", "محضرة طعام (كبة)"), ("hand mixer|stand mixer|mixer", "مضرب / عجان"),
    ("chopper", "كبة / فرامة"), ("meat grinder|mincer", "مفرمة لحمة"),
    ("electric kettle|kettle", "غلاية مياه"), ("toaster", "محمصة عيش"), ("sandwich maker|grill maker|contact grill", "ساندوتش ميكر / جريل"),
    ("microwave", "ميكروويف"), ("electric oven|oven", "فرن"), ("cooker|gas stove|stove|hob", "بوتاجاز"),
    ("rice cooker", "حلة أرز كهربا"), ("pressure cooker", "حلة ضغط"), ("cookware set|pots? set|cooking pot|casserole|saucepan", "طقم حلل / حلة"),
    ("frying pan|fry pan|pan", "طاسة"), ("knife set|knives|knife", "سكاكين"), ("cutting board", "لوح تقطيع"),
    ("water dispenser", "مبرد مياه"), ("water filter|water purifier", "فلتر مياه"),
    ("refrigerator|fridge", "ثلاجة"), ("deep freezer|freezer", "ديب فريزر"), ("dishwasher", "غسالة أطباق"),
    ("washing machine|washer dryer|washer", "غسالة"), ("tumble dryer|clothes dryer", "مجفف ملابس"),
    ("thermos|vacuum flask|flask", "ترمس"), ("water bottle|bottle", "زجاجة / قزازة"), ("lunch box|food container|container", "علبة حفظ أكل"),
    # home
    ("robot vacuum|robotic vacuum", "مكنسة روبوت"), ("vacuum cleaner|vacuum|hoover", "مكنسة كهربا"),
    ("steam iron|garment steamer|steamer|iron", "مكواة"), ("air conditioner|split ac", "تكييف"),
    ("air purifier", "منقي هوا"), ("humidifier", "جهاز ترطيب"), ("dehumidifier", "جهاز إزالة رطوبة"),
    ("ceiling fan|stand fan|tower fan|fan", "مروحة"), ("heater|radiator", "دفاية"), ("water heater|geyser", "سخان"),
    ("bed sheets?|bedsheets?|sheet set|fitted sheet", "ملاية سرير"), ("duvet cover|duvet|comforter|quilt", "لحاف / كوفرتة"),
    ("pillow ?cases?", "كيس مخدة"), ("pillow", "مخدة"), ("blanket", "بطانية"), ("mattress", "مرتبة"), ("towels?", "فوطة"),
    ("curtains?", "ستارة"), ("carpet|rug", "سجادة"), ("door", "باب"), ("lamp|light bulb|led bulb|bulb", "لمبة / أباجورة"),
    ("detergent|washing powder|laundry", "مسحوق غسيل"), ("dishwashing liquid|dish soap", "سائل أطباق"),
    ("tissues?|napkins?", "مناديل"), ("diapers?|nappies", "بامبرز"),
    # computers & electronics
    ("gaming laptop|laptop|notebook|macbook|chromebook", "لابتوب"), ("all-in-one|desktop pc|desktop", "كمبيوتر مكتبي"),
    ("monitor", "شاشة كمبيوتر"), ("keyboard", "كيبورد"), ("mouse pad|mousepad", "ماوس باد"), ("mouse", "ماوس"),
    ("webcam", "كاميرا ويب"), ("headset|headphones?|earphones?|earbuds|buds|airpods|in-ear|over-ear", "سماعة"),
    ("speaker|soundbar|sound bar", "سماعة / مكبر صوت"), ("microphone|mic", "مايك"),
    ("ssd|nvme|hard drive|hard disk|hdd", "هارد"), ("flash drive|usb drive|flash memory|memory card|micro ?sd|sd card", "فلاشة / كارت ميموري"),
    ("ram|ddr4|ddr5", "رامات"), ("graphics card|gpu|rtx|geforce|radeon", "كارت شاشة"), ("motherboard", "مازربورد"),
    ("processor|cpu", "بروسيسور"), ("power supply|psu", "باور سبلاي"), ("router|access point|mesh wifi|range extender", "راوتر"),
    ("printer", "طابعة"), ("ink cartridge|toner|ink", "حبر طابعة"), ("ups", "UPS (حماية كهربا)"),
    ("adapter|adaptor|converter|hub|dock|docking station", "وصلة / محول"), ("cable|cord", "كابل"),
    ("power bank|powerbank", "باور بانك"), ("charger|charging station|wireless charger", "شاحن"),
    ("screen protector|tempered glass", "اسكرينة"), ("phone case|back cover|case|cover", "جراب / كفر"),
    ("smart ?watch|watch", "ساعة"), ("fitness tracker|smart band|fitbit|band", "سوار ذكي"),
    ("tablet|ipad|galaxy tab", "تابلت"), ("smart ?phone|mobile phone", "موبايل"),
    ("smart tv|led tv|oled|qled|television|tv", "تلفزيون"), ("projector", "بروجيكتور"), ("receiver|satellite", "رسيفر"),
    ("camera|dslr|mirrorless|action cam", "كاميرا"), ("lens", "عدسة"), ("tripod", "حامل كاميرا (ترايبود)"),
    ("controller|gamepad|dualsense|joystick", "دراعة ألعاب"), ("playstation|ps5|ps4|xbox|nintendo switch|console", "جهاز ألعاب"),
    ("psn card|gift card|network card|store card", "كارت شحن ألعاب"),
    ("drone", "درون"), ("scooter", "سكوتر"), ("e-?bike|bicycle|bike", "عجلة"),
    # car
    ("car tires?|tyres?|tires?", "كاوتش عربية"), ("car battery", "بطارية عربية"), ("dash ?cam", "كاميرا عربية"),
    ("cassette player|car stereo|car screen", "كاسيت / شاشة عربية"), ("car charger", "شاحن عربية"),
    ("battery|batteries", "بطارية"),
    # clothes & bags
    ("puffer jacket|jacket|coat|parka", "جاكيت"), ("hoodie|sweatshirt", "هودي"), ("pullover|sweater|cardigan|jumper", "بلوفر"),
    ("t-?shirt|tee|polo shirt|polo", "تيشيرت"), ("shirt|blouse", "قميص"), ("jeans|trousers|pants|joggers|sweatpants|leggings", "بنطلون"),
    ("shorts?|bottom short", "شورت"), ("dress|abaya", "فستان / عباية"), ("skirt", "جيبة"), ("pajamas?|pyjamas?|sleepwear", "بيجامة"),
    ("socks", "شرابات"), ("underwear|boxers?|briefs", "ملابس داخلية"), ("sneakers|trainers|running shoes|shoes|boots|sandals|slippers|flip flops", "جزمة / شوز"),
    ("backpack|bag|handbag|wallet|purse|luggage|suitcase", "شنطة / محفظة"), ("sunglasses|eyeglasses", "نضارة"),
    ("cap|hat|beanie", "كاب / طاقية"), ("belt", "حزام"),
    # kids, sports, misc
    ("lego|building blocks|blocks", "مكعبات"), ("doll|plush|stuffed toy|teddy", "عروسة / دبدوب"),
    ("rc car|remote control car|rc airplane|radio control", "لعبة بالريموت"), ("puzzle|jigsaw", "بازل"),
    ("toy|toys|montessori", "لعبة أطفال"), ("stroller|pram", "عربية أطفال"), ("car seat", "كرسي عربية أطفال"),
    ("treadmill", "مشاية كهربا"), ("dumbbells?|kettlebell|weights", "دمبل / أوزان"), ("yoga mat|exercise mat|mat", "مات / سجادة رياضة"),
    ("football|soccer ball|basketball|ball", "كورة"), ("tent", "خيمة"),
    ("cat food|dog food|pet food", "أكل حيوانات"), ("cat litter|litter", "رمل قطط"),
    ("book|novel", "كتاب"), ("notebook|notepad|planner", "نوتة / أجندة"), ("pens?|pencils?|markers?", "أقلام"),
    ("chair|office chair|gaming chair", "كرسي"), ("desk|table", "مكتب / ترابيزة"), ("sofa|couch", "كنبة"), ("wardrobe|closet|shelf|shelves", "دولاب / رف"),
    ("drill|screwdriver|tool kit|toolset|tool set", "شنيور / عدة"),
    ("coffee|nescafe", "قهوة"), ("tea", "شاي"), ("chocolate", "شوكولاتة"), ("rice", "أرز"), ("oil", "زيت"),
]
# spec words ("16GB RAM 512GB SSD" in a laptop's title) name the thing only when nothing else does
_WEAK = {"هارد", "رامات", "بروسيسور", "كارت شاشة", "بطارية", "كابل", "زيت", "شاي", "قهوة", "باب", "كورة", "مايك", "توب / بادي"}
_PATTERNS = [(re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])", re.I), ar) for words, ar in _NOUNS]
_CUT = re.compile(r"\s(?:for|with|compatible|fits|-|–|\||\+)\s|[,(\[+]", re.I)
_FOR = re.compile(r"\s(?:for|compatible(?: with)?|fits)\s", re.I)
_ARABIC = re.compile(r"[\u0600-\u06FF]")


def _head_noun(part: str, strong_only: bool = False) -> str | None:
    found = []                                       # (end, -start, weak, arabic)
    for rx, ar in _PATTERNS:
        for m in rx.finditer(part):
            found.append((m.end(), -m.start(), ar in _WEAK, ar))
    strong = [f for f in found if not f[2]]
    if strong_only:
        found = strong
    return max(strong or found)[3] if (strong or found) else None   # the match that ends last: the head noun


def arabic_name(title: str | None, category: str | None = None) -> str | None:
    """What an English-named product is, in Arabic, or None (Arabic title, a phone, or no idea)."""
    t = (title or "").strip()
    if not t or category == "mobiles" or len(_ARABIC.findall(t)) >= 3:
        return None
    head = _CUT.split(t, maxsplit=1)[0]
    name = _head_noun(head)
    if name:
        return name
    m = _FOR.search(t)
    if m and m.start() <= len(head) + 1:            # "Protect for Airpods 4": a thing FOR airpods, not airpods
        target = _head_noun(_CUT.split(t[m.end():], maxsplit=1)[0], strong_only=True)
        return f"إكسسوار لـ {target}" if target else None
    name = _head_noun(t)
    if name:
        return name
    if category and category not in ("أخرى", "mobiles") and _ARABIC.search(category):
        return category                              # the store's section, when the title names nothing
    return None
