"""'Philips MG5730 Series 5000' says nothing to most people: a short Arabic word for what the thing is
('ماكينة حلاقة وتشذيب', 'كيبورد', 'قلاية هوائية'), shown under English product names.

The head noun of an English title is usually the LAST product word before ' for ', ' with ', ' - ', ','
('Washing Machine Feet Pads - Set of 4' is pads, not a washing machine), so that one wins."""
from __future__ import annotations

import re
from functools import lru_cache

from .arnouns import FACTS, NOUNS, WHICH

# (English words, Arabic). Longer phrases are listed before the words inside them.
_NOUNS: list[tuple[str, str]] = [
    # second hand check (2026-12-17). "~" = a spec word: names the thing only when nothing else does
    ("(?:pc|computer|gaming|mid|full|mini|micro)[- ]tower case|pc case|computer case|tower case", "كيسة كمبيوتر"),
    # a remote's title then lists the TVs it works with ("Tv Remote All Led Qled"): those words are its own
    ("(?:tv[- ]remote|(?:replacement|universal|ac|air conditioner|voice) remote(?: controls?)?|remote controls? (?:replacement|for))(?: [a-z0-9]+)*", "ريموت"),
    ("remote(?: controls?)?", "~ريموت"),
    ("air coolers?|evaporative coolers?|desert coolers?", "مبرد هواء (تكييف صحراوي)"),
    ("(?:dual mode|wireless|keyboard|mouse) combo", "كيبورد وماوس"),
    ("keyboard (?:and|&|\\+) mouse(?: set| combo| bundle)?|mouse (?:and|&) keyboard(?: set| combo)?", "كيبورد وماوس"),           # "Stand Fan With Remote Control": a fan
    ("(?:bath(?:tub|ub)?|basin|sink|kitchen|shower|wash ?basin) mixer|faucets?|water taps?", "خلاط / حنفية مية"),
    ("desktop", "~كمبيوتر مكتبي"),
    ("(?:dual|built-in|stereo|integrated) speakers?", "~سماعة / مكبر صوت"),
    ("ruler scale|rulers?", "مسطرة"), ("(?:reed |aroma |scent |oil )?diffusers?", "معطر جو / فواحة"),
    ("(?:power|charging|charger|usb|hdmi|network|ethernet|data|aux|audio|extension|printer|sata) cables?|patch cord",
     "سلك / كابل"),
    ("ink bottles?|ink cartridges?|printer ink|toner(?: cartridge)?", "حبر طابعة"),
    ("ear wax|ear (?:cleaning|pick)|earwax", "أداة تنظيف ودن"),
    ("intercom|door station|video doorbell|doorbell", "انتركم / جرس باب"),
    ("dashboard (?:pad|cover|mat)", "فرش طابلوه عربية"),
    ("electric planer|planer|drill(?: driver)?|angle grinder|grinder|jigsaw|circular saw|saw|screwdriver set|heat gun|glue gun", "عدة كهربا"),
    ("(?:ssd|hdd|nvme|m\\.2|hard drive) enclosure|enclosure", "علبة هارد"),
    ("panty|panties|boyshorts?|thongs?|briefs", "ملابس داخلية"),
    ("inspiron|ideapad|thinkpad|vivobook|zenbook|pavilion|aspire|latitude|elitebook|probook|victus|nitro 5|tuf gaming f\\d+", "~لابتوب"),
    ("drill bits?|saw blades?|hole saws?|grinding discs?|cutting discs?", "بنط / سلاح عدة"),
    ("badminton(?: set)?|rackets?|racquets?|paddle set", "مضرب"), ("nebuli[sz]ers?|inhalers?", "جهاز بخار (نيبولايزر)"),
    ("foot (?:rasp|file)|callus remover|pedicure(?: set| kit)?", "جهاز باديكير"),
    ("roller skates?|skate shoes?|ice skates?", "باتيناج"), ("swimming goggles?", "نضارة سباحة"),
    ("coffee pots?|dallah|turkish coffee pot|coffee maker pot", "كنكة / دلة قهوة"),
    ("cutlery tray|drawer organizer|cutlery organizer", "منظم أدراج"),
    ("sun ?shade|shade sail|shade net", "مظلة / شبكة تظليل"),
    ("wrist brace|knee (?:brace|support)|wrist support|ankle (?:brace|support)|back brace|brace", "دعامة / رباط ضاغط"),
    ("valve caps?|valve stem caps?", "غطا بلف كاوتش"),
    ("stove (?:foil|cover|protector)", "غطاء بوتاجاز"),
    # checked by hand on real titles: things that were named wrong (2026-12-17)
    ("(?:xiaomi|redmi|honor|lenovo|huawei|oppo|realme|samsung|galaxy|poco|oneplus|infinix|tecno) pad(?: \\d+\\w*)?|matepad|pad \\d+\\w*", "تابلت"),
    ("all-in-one (?:trimmer|series|styling)|style & shave|shave", "ماكينة حلاقة وتشذيب"),
    ("hangers?|clothes (?:rack|hanger)|tie rack|drying rack", "شماعة"),
    ("gloves?|mittens?", "جوانتي"), ("cooking gloves?|oven mitts?|kitchen gloves?", "جوانتي مطبخ"),
    ("spinning tops?|beyblade|spinner top", "بلبل (لعبة)"),
    ("tacks|nails|screws|bolts", "مسامير"),
    ("key holders?|key hooks?|key racks?", "علاقة مفاتيح"), ("key (?:lock )?box|key safe", "خزنة مفاتيح"),
    ("travel pots?|sample bottles?|travel bottles?|cosmetic jars?|pots", "علب صغيرة"),
    ("bikini|swimsuit|swimwear|burkini|swimming trunks?", "مايوه"), ("swimming goggles|goggles", "نضارة سباحة"),
    ("erasers?", "أستيكة"), ("radio", "راديو"),
    ("bustier|bralette|bras?|lingerie|corset|underwear|boxers?", "ملابس داخلية"),
    ("dental floss|floss picks?|floss", "خيط أسنان"),
    ("barcode (?:reader|scanner)|barcode", "قارئ باركود"),
    ("cpu (?:liquid |air )?cooler|liquid cooler|aio cooler", "مبرد بروسيسور"),
    ("heating pad|heat pad|heated pad", "وسادة تدفئة"),
    ("cooling pad|cooling stand|laptop cooler", "قاعدة تبريد بمروحة"),
    ("canvas|wall art|painting|poster|tableau", "لوحة حائط"),
    ("decals?|stickers?", "ستيكر"),
    ("rear ?view (?:camera|monitor|mirror)|car monitor|dash ?cam", "كاميرا / شاشة عربية"),
    ("tape player|car ?play|car stereo|car radio|car screen", "شاشة / كاسيت عربية"),
    ("(?:network|ethernet|gigabit|desktop|rackmount|poe) switch|switch hub", "سويتش شبكة"),
    ("mobile wi-?fi|mifi|pocket wi-?fi|4g (?:lte )?(?:router|modem)", "راوتر"),
    ("crisper tray|baking tray|trays?", "صينية"),
    ("makeup brush(?:es)?|lip brush|brush set|blending sponge", "فرشاة مكياج"),
    ("ropes?", "حبل"), ("umbrellas?|parasols?", "شمسية"), ("corner (?:connector|bracket)s?|brackets?", "زوايا تثبيت"),
    ("(?:braun|philips) (?:series \\d+ )?all-in-one|all-in-one style|style kit", "ماكينة حلاقة وتشذيب"),
    ("diaper bags?|duffel bags?|duffle bags?|travel bags?|tote bags?|laundry bags?|gym bags?|lunch bags?|school bags?|"
     "crossbody(?: bags?)?|sling bags?|shoulder bags?|weekender|pet carrier", "شنطة"),
    ("laptop(?: [a-z]+){0,4} (?:bags?|backpacks?|sleeves?|messenger)", "شنطة"), ("tea ?bags?", "شاي"),
    ("carry bags?|zipper bags?|storage bags?|bag", "~شنطة"),   # "Skateboard With Carry Bag": a skateboard
    ("skateboards?|penny boards?|longboards?", "سكيت بورد"), ("breast pumps?", "شفاط لبن للرضاعة"),
    ("rog strix|rog zephyrus|tuf gaming [af]\\d+|legion \\d|omen \\d|predator helios|loq \\d", "~لابتوب"),   # "Skateboard With Carry Bag": a skateboard
    ("luggage locks?|tsa locks?|suitcase locks?", "قفل شنطة سفر"), ("dust bags?|vacuum bags?", "أكياس مكنسة"),
    ("candy|candies|gumm(?:y|ies)|lollipops?|marshmallows?", "حلويات"),
    ("external (?:hard )?drives?|portable (?:hard )?drives?|hard drives", "هارد خارجي"),
    ("hdmi splitter|kvm switch|hdmi switch", "موزع HDMI"),
    ("perfumes?|eau de (?:parfum|toilette|cologne)|cologne|body splash|body mist", "برفان"),
    ("(?:creatine|vitamins?|multivitamins?|collagen|biotin|melatonin|omega(?: 3)?) (?:gumm(?:y|ies)|capsules|tablets|powder)|creatine|whey|protein powder|multivitamins?", "مكمل غذائي"),
    ("dual ?shock", "دراعة ألعاب"), ("espresso|arabica|robusta|intenso|coffee beans|ground coffee", "قهوة"),
    ("blood pressure monitor|sphygmomanometer", "جهاز ضغط"), ("thermometer", "ترمومتر"), ("glucometer|glucose meter", "جهاز سكر"),
    ("wax heater|wax warmer|depilatory wax|wax", "جهاز شمع لإزالة الشعر"),
    ("blackhead|pore (?:remover|cleaner|vacuum)|acne cleaner|facial cleanser|face cleansing brush", "جهاز تنظيف بشرة"),
    ("laptop memory|sodimm|memory ram|ram memory|ddr[345] ram", "رامات"),
    ("laptop (?:stand|holder)|phone (?:stand|holder)|stand|holder|mount", "حامل"),
    ("coffee filter|filter paper|drip coffee bags?", "فلتر قهوة"),
    ("table ?cover|tablecloth|table cloth", "مفرش ترابيزة"), ("key ?fob(?: cover)?|key cover|key case", "جراب مفتاح عربية"),
    ("jars?|canisters?|storage box(?:es)?|organi[sz]ers?|storage bins?|bins|storage baskets?", "برطمان / علبة تخزين"),
    ("tank top|crop top|sleeveless top", "توب / بادي"), ("top", "توب / بادي"),
    ("ring light", "رينج لايت"), ("necklace|bracelet|earrings?|anklet|pendant|jewelry|jewellery", "إكسسوار (سلسلة / حلق / انسيال)"),
    ("dinner(?:ware)? sets?|plates? sets?", "طقم أطباق"), ("mugs?|coffee cups?|tea cups?|glasses set|tumblers?", "مج / كوباية"),
    ("plates?|bowls?", "~أطباق"), ("cups?", "~كوباية"),       # "Ceramic Plates", "Dosing Cup", "World Cup": spec words
    ("(?:hair )?straighteners?|flat irons?", "مكواة فرد شعر"),
    ("garment steamers?|clothes steamers?|steamers?", "مكواة بخار للهدوم"), ("mouthwash|mouth rinse|fluoride rinse", "غسول فم"),
    ("(?:pet|dog|cat) (?:food )?bowls?", "طبق أكل للحيوانات"), ("mixing bowls?", "بولة خلط"),
    ("hot plates?", "سخان كهربا (هوت بليت)"), ("(?:cabinet|drawer|furniture) (?:cup )?(?:pulls?|knobs?|handles?)|cup pulls?", "مقابض دواليب"),
    ("door (?:handles?|knobs?|levers?)", "أكرة / مقبض باب"),
    ("spray guns?|paint guns?", "مسدس رش"), ("(?:cat|pet|dog) feeders?|automatic feeders?", "أكالة للقطط والكلاب"),
    ("corner (?:plates?|brackets?)", "زوايا معدن"), ("nail files?|nail trimmers?|nail clippers?", "مبرد / قصافة ضوافر"),
    ("patches", "لزق (باتش)"), ("spin mops?|electric mops?", "مساحة / ممسحة"), ("mops?", "~مساحة / ممسحة"), ("scoop|spatula|ladle|spoons?|forks?|whisk", "أدوات مطبخ"),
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
    ("feet pads|anti-vibration pads|furniture pads", "قواعد للعفش والأجهزة"), ("pads?", "~قواعد / وسادات"),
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
    ("(?:ceiling|stand|tower|pedestal|table|desk|wall mount|wall|exhaust|floor|box|usb|mini|electric|stroller|clip|neck|handheld|portable|rechargeable) fans?", "مروحة"),
    ("fans?", "~مروحة"), ("heater|radiator", "دفاية"), ("water heater|geyser", "سخان"),
    ("bed sheets?|bedsheets?|sheet set|fitted sheet", "ملاية سرير"), ("duvet cover|duvet|comforter|quilt", "لحاف / كوفرتة"),
    ("pillow ?cases?", "كيس مخدة"), ("pillow", "مخدة"), ("blanket", "بطانية"), ("mattress", "مرتبة"), ("towels?", "فوطة"),
    ("curtains?", "ستارة"), ("carpet|rug", "سجادة"), ("door", "باب"), ("lamp|light bulb|led bulb|bulb", "لمبة / أباجورة"),
    ("detergent|washing powder|laundry", "مسحوق غسيل"), ("dishwashing liquid|dish soap", "سائل أطباق"),
    ("tissues?|napkins?", "مناديل"), ("diapers?|nappies", "بامبرز"),
    # computers & electronics
    ("gaming laptop|laptop|notebook|macbook|chromebook", "لابتوب"), ("all-in-one (?:pc|desktop|computer)|desktop pc|desktop computer|tower pc|pc tower|mini pc", "كمبيوتر مكتبي"),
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
    ("controller|game ?pad|dualsense|joystick", "دراعة ألعاب"), ("playstation|ps5|ps4|xbox|nintendo switch|console", "جهاز ألعاب"),
    ("psn card|gift card|network card|store card", "كارت شحن ألعاب"),
    ("drone", "درون"), ("scooter", "سكوتر"), ("e-?bike|bicycle|bike", "عجلة"),
    # car
    ("car tires?|tyres?|tires?", "كاوتش عربية"), ("car battery", "بطارية عربية"), ("dash ?cam", "كاميرا عربية"),
    ("cassette player|car stereo|car screen", "كاسيت / شاشة عربية"), ("car charger", "شاحن عربية"),
    ("battery|batteries", "بطارية"),
    # clothes & bags
    ("puffer jacket|jacket|coat|parka", "جاكيت"), ("hoodie|sweatshirt", "هودي"), ("pullover|sweater|cardigan|jumper(?! wires?)", "بلوفر"),
    ("t-?shirt|tee|polo shirt|polo", "تيشيرت"), ("shirt|blouse", "قميص"), ("jeans|trousers|pants|joggers|sweatpants|leggings", "بنطلون"),
    ("shorts|bottom short|short(?=\\s*(?:$|[-,|(/]))", "شورت"), ("dress|abaya", "فستان / عباية"), ("skirt", "جيبة"), ("pajamas?|pyjamas?|sleepwear", "بيجامة"),
    ("socks", "شرابات"), ("underwear|boxers?|briefs", "ملابس داخلية"), ("sneakers|trainers|running shoes|shoes|boots|sandals|slippers|flip flops", "جزمة / شوز"),
    ("backpacks?|daypacks?|handbags?|rucksacks?", "شنطة"), ("wallets?|purses?|card holders?", "محفظة"),
    ("luggage|suitcases?|trolley bags?|carry-on", "شنطة سفر بعجل"), ("sunglasses|eyeglasses", "نضارة"),
    ("cap|hat|beanie", "كاب / طاقية"), ("belt", "حزام"),
    # kids, sports, misc
    ("lego|building blocks|blocks", "مكعبات"), ("doll|plush|stuffed toy|teddy", "عروسة / دبدوب"),
    ("rc car|remote control car|rc airplane|radio control", "لعبة بالريموت"), ("puzzle|jigsaw", "بازل"),
    ("toy|toys|montessori", "لعبة أطفال"), ("stroller|pram", "عربية أطفال"), ("car seat", "كرسي عربية أطفال"),
    ("treadmill", "مشاية كهربا"), ("dumbbells?|kettlebell|weights", "دمبل / أوزان"), ("yoga mat|exercise mat|mat", "مات / سجادة رياضة"),
    ("football|soccer ball|basketball|ball", "كورة"), ("tent", "خيمة"),
    ("cat food|dog food|pet food", "أكل حيوانات"), ("cat litter|litter", "رمل قطط"),
    ("book|novel", "كتاب"), ("notebook|notepad|planner", "نوتة / أجندة"), ("pens?|pencils?|markers?", "أقلام"),
    ("chair|office chair|gaming chair", "كرسي"), ("ironing (?:table|board)s?|iron tables?", "ترابيزة مكوة"), ("dining (?:table|set)s?|dining room tables?", "ترابيزة سفرة"),
    ("(?:work|preparation|prep|kitchen work) tables?", "ترابيزة شغل"), ("desks?", "مكتب"), ("tables?", "ترابيزة"), ("sofa|couch", "كنبة"), ("wardrobe|closet|shelf|shelves", "دولاب / رف"),
    ("drill|screwdriver|tool kit|toolset|tool set", "شنيور / عدة"),
    ("cleaning kit|cleaning set|cleaning tool|cleaner kit", "أدوات تنظيف"),
    ("coffee|nescafe", "قهوة"), ("tea", "شاي"), ("chocolate", "شوكولاتة"), ("rice", "أرز"), ("oil", "زيت"),
]
# spec words ("16GB RAM 512GB SSD" in a laptop's title) name the thing only when nothing else does
_WEAK = {"هارد", "رامات", "بروسيسور", "كارت شاشة", "بطارية", "كابل", "زيت", "شاي", "قهوة", "باب", "كورة", "مايك", "توب / بادي",
         "جهاز ألعاب"}   # "Game Pad DualSense PlayStation 5": a controller; the console only says what it's for
_PATTERNS = [(re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])", re.I), ar) for words, ar in [*NOUNS, *_NOUNS]]
_WEAK_RX = {rx for rx, ar in _PATTERNS if ar.startswith("~")}     # spec words: "PoE Switch ... Desktop"
_PATTERNS = [(rx, ar.lstrip("~")) for rx, ar in _PATTERNS]
_CUT = re.compile(r"\s(?:for|with|compatible|fits|-|–|\||\+)\s|[,(\[+]", re.I)
_FOR = re.compile(r"\s(?:for|compatible(?: with)?|fits)\s", re.I)
_ARABIC = re.compile(r"[\u0600-\u06FF]")
_PERSON = re.compile(r"(?:kids|children|child|men|women|man|woman|ladies|baby|babies|boys?|girls?|adults?|him|her|"
                     r"teens?|toddlers?|infants?|unisex|home|everyone|business|office use)(?![a-z])", re.I)


def _starts(words: str) -> set[str]:
    """How a match of this pattern may begin: the first three letters of every run of letters in it. A match starts at
    a word's start, so only the patterns that share a beginning with one of the title's words need trying."""
    out = set()
    for m in re.finditer(r"(\\[a-z.])|([a-z]+)(\??)", words):
        if m.group(1):
            if m.group(1) == "\\d":
                out.add("#")
            continue
        run = m.group(2)[:-1] if m.group(3) else m.group(2)
        out |= {run[:3], m.group(2)[:3]}
    if re.search(r"(?:^|[|(: ])\d", words):
        out.add("#")
    return {s or "*" for s in out}


_BY_START: dict[str, list[int]] = {}
for _i, (_words, _) in enumerate([*NOUNS, *_NOUNS]):
    for _s in _starts(_words):
        _BY_START.setdefault(_s, []).append(_i)


def _candidates(part: str) -> list[int]:
    at = set(_BY_START.get("*", ()))
    for w in set(re.findall(r"[a-z]+|\d", part.lower())):
        for k in ({w[:1], w[:2], w[:3]} if w.isalpha() else {"#"}):
            at.update(_BY_START.get(k, ()))
    return sorted(at)


def _head_noun(part: str, strong_only: bool = False) -> str | None:
    found = []                                       # (end, -start, weak, arabic)
    for i in _candidates(part):
        rx, ar = _PATTERNS[i]
        for m in rx.finditer(part):
            found.append((m.end(), -m.start(), ar in _WEAK or rx in _WEAK_RX, ar))
    weak_spans = [(-f[1], f[0]) for f in found if f[2]]
    found = [f for f in found if f[2] or not any(s <= -f[1] and f[0] <= e for s, e in weak_spans)]
    strong = [f for f in found if not f[2]]          # ("Dual speaker": the speaker inside a spec phrase is spec)
    if strong_only:
        found = strong
    return max(strong or found)[3] if (strong or found) else None   # the match that ends last: the head noun


# "شنطة" alone says little: which bag it is, from the strongest hint anywhere in the title
_BAG_KINDS = [
    ("pet carrier|(?:cat|dog|pet)s? (?:carrier|backpack)|space capsule", "شنطة لنقل القطط والحيوانات"),
    ("diaper|nappy|baby bag|mommy|mothers?|maternity|nursing", "شنطة مستلزمات البيبي"),
    ("stroller|pram|pushchair", "شنطة لعربية الأطفال"),
    ("lunch", "شنطة أكل (لانش بوكس)"), ("laundry", "شنطة غسيل"), ("shoe bags?", "شنطة جزم"),
    ("laptop|notebook|macbook|15\\.6|17\\.3|business", "شنطة لابتوب"),
    ("school|kids?|children|nursery|pre-?school|boys|girls", "شنطة مدرسة / أطفال"),
    ("duffel|duffle|gym|weekender|swim|sports?|drawstring", "شنطة جيم / رياضة"),
    ("cross(?:body)?|sling|shoulder|handbag|tote|clutch|crochet|evening", "شنطة إيد / كتف"),
    ("travel|carry on|trip", "شنطة سفر"),
    ("backpack|daypack|rucksack", "شنطة ضهر"), ("ladies|women", "شنطة إيد / كتف"),
]
_BAG_NAME_ONLY = {"شنطة مدرسة / أطفال", "شنطة إيد / كتف", "شنطة سفر"}
_BAG_RX = [(re.compile(rf"(?<![a-z])(?:{w})(?![a-z])", re.I), ar) for w, ar in _BAG_KINDS]


@lru_cache(maxsize=50000)
def arabic_name(title: str | None, category: str | None = None) -> str | None:
    """What an English-named product is, in Arabic, or None (Arabic title, a phone, or no idea)."""
    name = _arabic_name(title, category)
    if name == "شنطة":     # who it's for counts only in the name itself ("..., Cute Fashion Girls" is a slogan)
        t = title or ""
        first = re.split(r"\s[-–|]\s|,|\(", t, maxsplit=1)[0]
        return next((ar for rx, ar in _BAG_RX if rx.search(first if ar in _BAG_NAME_ONLY else t)), "شنطة")
    return name


_WHICH_RX = {name: [(re.compile(rf"(?<![a-z])(?:{w})(?![a-z])", re.I) if w else None, ar) for w, ar in ways] for name, ways in WHICH.items()}
_FITS_ONLY = re.compile(r"\b(?:uniq|skinarma|pipetto|dbramante\d*|laut|spigen|uag|coehl)\b", re.I)      # they make cases, and don't say so


@lru_cache(maxsize=150000)
def exact_name(title: str | None, category: str | None = None) -> str | None:
    """arabic_name for people to read: one thing, not a pair to choose from ("مقص / كتر / دباسة")."""
    name, t = arabic_name(title, category), title or ""
    if category == "mobiles" or len(_ARABIC.findall(t)) >= 3:
        return None
    if _FITS_ONLY.search(t) and re.search(r"iphone|ipad|galaxy", t, re.I) and (name in (None, "تابلت", category) or name.startswith("إكسسوار")):
        return "جراب تابلت" if re.search(r"ipad|galaxy tab", t, re.I) else "جراب موبايل"
    if not name:
        return None
    if (name in ("رامات", "هارد", "كارت شاشة", "شاشة") and re.search(r"(?:\bcore\b|ryzen|celeron|\bi[3579]\b)", t, re.I)
            and re.search(r"inspiron|latitude|vostro|thinkpad|ideapad|loq|legion|vivobook|zenbook|pavilion|victus|omen|modern|katana|thin|aspire|nitro|laptop|notebook", t, re.I)):
        return "لابتوب"                               # "DELL Inspiron 3530 Intel Core i7 1TB SSD 16GB DDR4"
    if name.startswith(("إكسسوار لـ جراب", "إكسسوار لـ حامل", "إكسسوار لـ شاحن", "إكسسوار لـ شنطة", "إكسسوار لـ إسكرينة")):
        name = name[11:]                              # "for Galaxy A34 Shield Phone Case": the case itself, not a thing for a case
    pre, base = ("إكسسوار لـ ", name[11:]) if name.startswith("إكسسوار لـ ") else ("", name)
    for rx, ar in _WHICH_RX.get(base, ()):
        if rx is None or rx.search(t):
            return pre + ar
    return name


_FACT_RX = [(sort, re.compile(rf"(?<![a-z0-9-])(?:{w})(?![a-z0-9])", re.I), ar) for sort, w, ar in FACTS]
_FACT_WORDS = {ar.split()[0]: rx for _, rx, ar in reversed(_FACT_RX) if " " not in ar}
_FACT_WORDS.update({w: next(rx for _, rx, ar in _FACT_RX if ar == of) for w, of in {
    "رجالى": "رجالي", "نسائي": "حريمي", "حريمى": "حريمي", "اطفال": "للأطفال", "بيبي": "للبيبي", "جلد": "جلد", "سودا": "أسود", "بيضا": "أبيض",
    "ازرق": "أزرق", "احمر": "أحمر", "ستانلس": "ستانلس", "لاسلكيه": "لاسلكي"}.items()})


def _plain(text: str) -> list[str]:
    from .catalog import normalize_text
    return [_bare(w).replace("ة", "ه") for w in _AR_WORD.findall(normalize_text(text))]


@lru_cache(maxsize=1)
def _names() -> list[tuple[tuple[str, ...], str, str]]:
    """Every name exact_name can give: (its words, it, the pair it comes from)."""
    out = []
    for raw in dict.fromkeys(ar for _, ar in _PATTERNS):
        for shown in [ar for _, ar in WHICH.get(raw, ())] or [raw]:
            out += [(tuple(_plain(part)), shown, raw) for part in re.split(r"\s/\s", shown)]
    return out


def titles_called(query: str):
    """(test, beginnings): the English titles an Arabic search means, for things the dictionary of spellings doesn't have:
    "زعانف" -> a test that passes "SPURT Silicon Swimming Fins". The beginnings
    are of the English words that can name it, for a first quick look. None when it names nothing we know."""
    asked, latin = _plain(query), re.findall(r"[a-z0-9]{2,}", (query or "").lower())
    if not asked:
        return None
    asked = {w for w in asked if w not in ("احسن", "افضل", "ارخص", "عايز", "عاوز", "سعر", "اسعار")}
    facts = [(_bare(w).replace("ة", "ه"), rx) for w, rx in _FACT_WORDS.items()]
    all_names = _names()
    hit = [(shown, raw) for ws, shown, raw in all_names if ws and ws[0] in asked and asked <= set(ws)]
    also = []                                         # "شبشب رجالي": and who it's for, its colour, what it's made of
    if not hit:
        also = [(w, rx) for w, rx in facts if w in asked]
        asked = asked - {w for w, _ in also}
        hit = [(shown, raw) for ws, shown, raw in all_names if asked and ws and ws[0] in asked and asked <= set(ws)]
    if not hit:
        return None
    shown, raws = {h[0] for h in hit}, {h[1] for h in hit}
    rx = [r for r, ar in _PATTERNS if ar in raws]
    begin = set().union(*(_starts(w) for w, ar in [*NOUNS, *_NOUNS] if ar.lstrip("~") in raws)) - {"*", "#"}
    words = asked - set(latin)

    def test(title: str) -> bool:
        if len(_ARABIC.findall(title)) >= 3:          # an Arabic title is that thing when it begins with it
            first = _plain(title)[:5]
            every = _plain(title)
            return (all(any(w == f or (len(w) > 3 and f.startswith(w)) for f in first) for w in words)
                    and all(any(w in f for f in every) for w, _ in also))
        low = title.lower()
        return (all(w in low for w in latin) and all(rx_.search(title) for _, rx_ in also) and any(r.search(title) for r in rx) and exact_name(title) in shown)
    return test, sorted(b for b in begin if not any(b != c and b.startswith(c) for c in begin))


_PIECES = re.compile(r"(?<![\w.])(\d{1,4})\s?-?\s?(?:pcs?|pieces?|piece set)(?![a-z])|(?:set|pack) of (\d{1,4})(?!\d)", re.I)
_AMOUNT = re.compile(r"(?<![\w.])(\d{1,4}(?:\.\d{1,2})?)\s?(ml|gm|grams?|g|kg|l|liters?|litres?|watts?|w|mah|inch(?:es)?|servings|capsules|tablets|hp)(?![a-z0-9])", re.I)
_UNIT_AR = {"ml": "مل", "gm": "جرام", "gram": "جرام", "grams": "جرام", "g": "جرام", "kg": "كيلو", "l": "لتر", "liter": "لتر", "liters": "لتر",
            "litre": "لتر", "litres": "لتر", "watt": "وات", "watts": "وات", "w": "وات", "mah": "مللي أمبير", "inch": "بوصة", "inches": "بوصة",
            "servings": "جرعة", "capsules": "كبسولة", "tablets": "قرص", "hp": "حصان"}


def arabic_line(title: str | None, category: str | None = None, most: int = 3) -> str | None:
    """What it is, then the few things the title says about it: "زعانف سباحة · سيليكون · قصير · أسود"."""
    name = exact_name(title, category)
    if not name or name == category:
        return name
    t, facts, had = title or "", [], set()
    if m := _PIECES.search(t):
        n = int(m.group(1) or m.group(2))
        if 1 < n <= 1000:
            facts.append(f"{n} قطع" if n <= 10 else f"{n} قطعة")
    if m := _AMOUNT.search(t):
        n, unit = m.group(1), m.group(2)
        if not (unit.lower() == "g" and (float(n) < 10 or n in ("16", "32", "64", "128", "256", "512"))):      # "4G", "256G"
            facts.append(f"{n} {_UNIT_AR[unit.lower()]}")
    said = name
    for sort, rx, ar in _FACT_RX:
        if (sort in had and sort != "how") or ar in said or len(facts) >= most:
            continue
        if rx.search(t):
            had.add(sort)
            facts.append(ar)
            said += " " + ar
    return " · ".join([name, *facts[:most]])


def _arabic_name(title: str | None, category: str | None = None) -> str | None:
    t = (title or "").strip()
    if not t or category == "mobiles" or len(_ARABIC.findall(t)) >= 3:
        return None
    from .catalog import drop_packaging
    t = drop_packaging(t)                            # "Coffee 250 GM - Bag": the bag is the packaging
    head = _CUT.split(t, maxsplit=1)[0]
    name = _head_noun(head)
    if name:
        return name
    m = _FOR.search(t)
    if m and _PERSON.match(t[m.end():]):               # "Conditioner For Kids": who it's for, not an add-on
        m = None
    if m and m.start() <= len(head) + 1:            # "Protect for Airpods 4": a thing FOR airpods, not airpods
        after = _CUT.split(t[m.end():], maxsplit=1)[0]
        target = _head_noun(after, strong_only=True)
        if not target and _head_noun(after) == "جهاز ألعاب":      # "Sleeping Dogs for PS4": a game
            return "لعبة فيديو"
        return f"إكسسوار لـ {target}" if target else None
    name = _head_noun(t)
    if name == "جهاز ألعاب":                         # "Grand Theft Auto V - PlayStation 4": the console is only where it runs
        return "لعبة فيديو"
    if name:
        return name
    if category and category not in ("أخرى", "mobiles") and _ARABIC.search(category):
        return category                              # the store's section, when the title names nothing
    return None


# ---------- "كيبورد" should find keyboards, not a cleaning kit "for laptop - headphones - keyboard" ----------
_ACCESSORY_WORDS = {"جراب", "كفر", "غطاء", "اسكرينه", "اسكرينة", "لاصق", "لاصقه", "لاصقة", "حامل", "ستاند", "شاحن",
                    "كابل", "كيبل", "وصله", "وصلة", "مجموعه", "مجموعة", "طقم", "ادوات", "أدوات", "منظف", "فرشاه",
                    "فرشاة", "فرشة", "حقيبه", "حقيبة", "شنطه", "شنطة", "حافظه", "حافظة", "قطعه", "قطعة", "قطع",
                    "بطاريه", "بطارية", "حمايه", "حماية", "واقي", "ستيكر", "ملصق", "مفرش", "منظم", "ريموت",
                    "سير", "فلتر", "خرطوم", "رف", "قاعده", "قاعدة", "مسند", "علبه", "علبة", "بديل", "غيار",
                    "وحده", "وحدة", "محول", "طاوله", "طاولة", "ترابيزه", "ترابيزة", "باسكيت"}
_FOR_A = {"اكسسوار", "اكسسوارات", "قطعة", "قطعه", "غيار", "لوازم", "مستلزمات", "منظف", "ترابيزة", "علبة", "حامل", "فرشة", "فرشاة", "راس", "ورق",
          "جراب", "غطا", "شاحن", "سنون", "ماسك", "مبرد", "مروحة", "كيس", "شنطة", "حماية", "استيك", "ماكينة", "صبغة", "مفرش", "واقي"}
_TOY = re.compile(r"للأطفال|للاطفال|لعبه|لعبة|العاب|ألعاب|toy|kids", re.I)
_SPARE = re.compile(r"بديله|بديلة|بديل ل|replacement|spare part|قطع غيار|قطعة غيار", re.I)
_AR_WORD = re.compile(r"[\u0621-\u064A]+")


def _bare(w: str) -> str:
    w = w.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي")
    for pre in ("وال", "ال", "و"):
        if w.startswith(pre) and len(w) - len(pre) >= 3:
            return w[len(pre):]
    return w


# every Arabic word that names a kind of product (from the list above and the sections)
def _type_words() -> set[str]:
    from .catalog import SECTIONS
    words = set()
    for _, ar in _NOUNS:
        words.update(_bare(w) for w in _AR_WORD.findall(ar))
    for _, kws in SECTIONS:
        for k in kws:
            ws = _AR_WORD.findall(k)
            if len(ws) == 1:
                words.add(_bare(ws[0]))
    words |= {"ايفون", "ايباد", "بلايستيشن", "بلاي", "ايربودز", "ماك", "ماكبوك", "جالاكسي"}
    return words - {"كهربا", "اطفال", "عربيه", "عربية", "ذكي", "ذكية", "ذكيه", "تنظيف", "ادوات"}


_TYPES: set[str] | None = None


def is_main_item(title: str, query: str) -> bool | None:
    """Is this product the thing asked for, or something FOR it? None when the query isn't a product type
    ('A57', 'توشيبا', 'samsung': names and models are left alone)."""
    global _TYPES
    if _TYPES is None:
        _TYPES = _type_words()
    if re.search(r"\d", query or ""):
        return None
    q = [_bare(w) for w in _AR_WORD.findall(query or "")]
    if not q or len(q) > 3 or q[0] not in _TYPES:
        return None
    if _TOY.search(title or "") and not _TOY.search(query):
        return False                                  # a toy vacuum is not a vacuum
    if _SPARE.search(title or "") and not _SPARE.search(query):
        return False                                  # "شاشة LCD بديلة لأجهزة Huawei" is a spare part
    words = [_bare(w) for w in _AR_WORD.findall(title or "")]
    if len(words) < 2:                                # an English title: what it is, in Arabic
        name = arabic_name(title) or ""
        return any(q[0] in ws and not any(w in _FOR_A for w in ws[:ws.index(q[0])])
                   for ws in ([_bare(w) for w in _AR_WORD.findall(part)] for part in re.split(r"\s/\s|\(", name)))
    head = words[:3]                                  # the kind of thing comes first in an Arabic title
    if q[0] not in head:
        return False
    pos = head.index(q[0])
    return not any(w in _ACCESSORY_WORDS or _bare(w) in {_bare(a) for a in _ACCESSORY_WORDS} for w in head[:pos])


_APPLIANCES = {"ثلاجه", "مكنسه", "مكواه", "خلاط", "غساله", "ميكروويف", "بوتاجاز", "قلايه هوائيه", "مفرمه", "عجانه",
               "غلايه", "توستر", "فرن", "كاميرا", "لابتوب", "تابلت"}
_FOR_KIDS = re.compile(r"للأطفال|للاطفال|لعبه|لعبة|(?<![a-z])(?:toys?|kids)(?![a-z])", re.I)
_AR_FOR = re.compile(r"(?<![\u0621-\u064a])(?:مع|يناسب|متوافق|متوافقه|لاجهزه|من اجل|مناسب)(?![\u0621-\u064a])")
# a word after the English name that makes it another thing: "keyboard cleaning kit", "laptop housing"
_PART_AFTER = re.compile(r"(?<![a-z])(?:kits?|sockets?|hard ?shells?|shells?|cases?|covers?|housing|batter(?:y|ies)|chargers?|stands?|bags?|backpacks?|sleeves?|"
                         r"cables?|straps?|bands?|cleaners?|cleaning|skins?|stickers?|parts?|hinges?|heads?|trolley|boards?|bowls?|"
                         r"faucets?|toys?|holders?|brackets?|filters?|printheads?|adapters?|docks?|docking|tables?|cups?|pads?|"
                         r"organi[sz]ers?|racks?|shelf|shelves|feet|mats?|diffusers?|atomi[sz]ers?|safe|flat|memory|ram|games?|"
                         r"locks?|mirrors?|goggles|helmets?|gloves?|pumps?|legs?|keyboard cover|screen protector|remote)(?![a-z])")


def is_kind(title: str, kind, query: str) -> bool:
    """Is this product the kind of thing asked for (a group from spellings.py), or something FOR it?"""
    from .catalog import _group_in, _has, normalize_text
    from .spellings import GROUPS, _PHRASE, _WHERE, is_console, something_else
    if _FOR_KIDS.search(title or "") and kind & _APPLIANCES and not _FOR_KIDS.search(query):
        return False                                  # a toy vacuum is not a vacuum
    if _SPARE.search(title or "") and not _SPARE.search(query):
        return False
    t = normalize_text(title)
    if something_else(t, kind, normalize_text(query)):
        return False
    if is_console(kind):                              # its title said so ("بلايستيشن 5 سليم" is also a "بلايستيشن")
        return True

    def place(text: str) -> int | None:               # where this kind is first named
        at = [min(text.find(p) for p in a.split("&")) for a in kind if _has(text, a, True)]
        return min(at) if at else None

    def others(text: str) -> list[tuple[int, int]]:   # the other things it names: (where, end)
        return [(m.start(1), m.end()) for m in _PHRASE.finditer(text)
                if GROUPS[_WHERE[m.group(1)]][2] and m.group(1) not in kind]
    if len(_AR_WORD.findall(t)) < 2:                  # an English title: its first part names it, last word first
        head = _CUT.split(t, maxsplit=1)[0]
        named = [m for m in _PHRASE.finditer(head) if m.group(1) in kind]
        name = arabic_name(title) or ""
        own = any(normalize_text(x).strip().startswith(a.split("&")[0]) for x in re.split(r"\s/\s|\(", name) for a in kind)
        if named and name and not own and (name.startswith(("قطعة غيار", "إكسسوار ")) or name.split()[0] in _FOR_A):
            return False                              # "Laptop Socket DC Power Dell", "Laptop Business Waterproof Bag"
        if named:
            after = " ".join(re.split(r"\bwith\b", head[named[-1].end():])[0].split()[:3])
            if not _PART_AFTER.search(after) and not any(a < 2 for a, _ in others(after) if not after.startswith("oven")):
                return True
            return False
        name = arabic_name(title)
        if name:
            # the name begins with it: "قطعة غيار لابتوب" isn't a laptop, "طقم حلل" is pots
            parts = [re.sub(r"^(?:طقم|جهاز) ", "", normalize_text(x).strip()) for x in re.split(r"\s/\s|\(", name)]
            return any(_group_in(x, kind) and any(x.startswith(a.split("&")[0]) for a in kind) for x in parts)
        return _group_in(head, kind) and not _PART_AFTER.search(head)
    # an Arabic one: the first thing it names is what it is ("مبرد مياه مع ثلاجة" is a cooler with a fridge)
    head = _AR_FOR.split(t, maxsplit=1)[0]
    ends = [m.end() for m in _AR_WORD.finditer(head)][:7]
    head = head[:ends[-1]] if ends else head
    mine = place(head)
    if mine is None:
        return False
    if head[max(0, mine - 2):mine] == "لل" and head[:max(0, mine - 2)].strip():
        return False                                  # "ضوء للدراجة": for one, not one
    for start, end in others(head):
        if start == mine:                             # "غساله اطباق" begins with "غساله": a dishwasher all the same
            return False
        # side by side they are one thing ("فرن ميكروويف"), unless the first is an add-on ("شاحن لاب توب")
        if start < mine and (mine - end > 1 or _bare(head[start:end]) in _ACCESSORY_BARE or
                             any(_bare(w) in _ACCESSORY_BARE for w in _AR_WORD.findall(head[start:end]))):
            return False
    return not any(_bare(w) in _ACCESSORY_BARE and w not in kind for w in _AR_WORD.findall(head[:mine]))


@lru_cache(maxsize=150000)
def kinds_of(title: str, name: str | None = None) -> list[int]:
    """The rows of the dictionary of spellings this product is (not is for)."""
    from .catalog import normalize_text
    from .spellings import GROUPS, _PHRASE, _WHERE, kind_of
    text = normalize_text(title) + " | " + normalize_text(name or "")
    rows = {_WHERE[m.group(1)] for m in _PHRASE.finditer(text)}
    return sorted(i for i in rows if GROUPS[i][2] and is_kind(title, kind_of(i), ""))


def asks_for_the_kind(query: str, kind) -> bool:
    """Does the search want the thing itself? "دراع بلايستيشن 5" and "ps5 controller" want what is for it: a word
    we don't know before the name in Arabic, or after it in English."""
    from .catalog import normalize_text
    from .spellings import _PHRASE, sizes
    q = normalize_text(query)
    at = [m for m in _PHRASE.finditer(q) if m.group(1) in kind]
    if not at:
        return True
    rest = q[at[-1].end():] if kind.asked.isascii() else q[:at[0].start()]
    if kind.asked.isascii() and _PART_AFTER.search(rest):
        return False
    known = _PHRASE.sub(" ", sizes(rest)[1])          # "55 بوصة شاشة" asks for the screen
    return not any(len(w) > 2 and w not in _FREE_WORDS for w in re.findall(r"(?<![0-9a-z])[a-z]+(?![0-9a-z])|[\u0621-\u064a]+", known))


_FREE_WORDS = {"inch", "gaming", "smart", "watt", "burners", "burner", "liter", "liters", "foot", "feet", "with", "ram", "ssd",
               "core", "intel", "ryzen", "black", "white", "silver", "grey", "gray", "red", "blue", "inverter", "front", "load",
               "احسن", "افضل", "ارخص", "اسعار", "سعر", "عروض", "جهاز", "عايز", "عاوز"}
_ACCESSORY_BARE = {_bare(w).replace("ة", "ه") for w in _ACCESSORY_WORDS}
