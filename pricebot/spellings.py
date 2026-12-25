"""One dictionary of how people and stores write the same thing, for the bot's search and the Mini App's.

"تلاجة" / "ثلاجة" / "fridge", "غسالة 8 كيلو" / "8 كجم" / "8kg", "شاشة 55 بوصة" / 'tv 55"': whatever the
person types has to find what every store calls it. Everything here is written normally; it is normalised
(one alef, ه for ة, ي for ى) when the module loads.

"a&b" is both words, anywhere in the title ("قلاية فيليبس هوائية"). A row is (spellings, wider names): the wider names also count as the thing, but asking for one of them
means only it ("لابتوب" finds a ThinkPad; "thinkpad" doesn't find every laptop)."""
from __future__ import annotations

import re

THINGS: list[tuple[str, str]] = [
    ("نضارة شمس|نظارة شمس|نضارة شمسية|نظارة شمسية|نظارات شمس|نظارات شمسية|نضارات شمس|نظاره&شمسيه|sunglasses|sun glasses|sunglass", ""),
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
    ("سماعة|سماعات|هيدفون|هيدفونز|هيد فون|ايرفون|headphones|headphone|earphones|earphone|earbuds|headset", "ايربودز|airpods|freebuds"),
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
    ("غلاية|كاتيل|كاتل|غلاية مياه|kettle", ""),
    ("توستر|محمصة خبز|toaster", ""),
    ("ماكينة قهوة|مكنة قهوة|ماكينة القهوة|ماكينة اسبريسو|coffee maker|coffee machine|espresso machine", ""),
    ("مكنة حلاقة|ماكينة حلاقة|ماكينة الحلاقة|shaver|trimmer", ""),
    ("سشوار|مجفف شعر|مجفف الشعر|hair dryer", ""),
    ("برفان|برفيوم|بيرفيوم|عطر|عطور|بارفان|perfume|parfum|eau de toilette", ""),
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
    ("واقي شمس|واقي الشمس|كريم شمس|صن بلوك|صن سكرين|sunscreen|sunblock|sun screen", ""),
    ("مبرد مياه|كولدير|كولدير مياه|water dispenser", ""),
    ("سماعة بلوتوث|speaker|speakers|سبيكر|مكبر صوت", ""),
    ("حامل شاشة|حامل شاشه|ذراع شاشة|دراع شاشة|ستاند شاشة|حامل تلفزيون|حامل تليفزيون|حامل&تلفزيون|حامل&تليفزيون|حامل&شاشه|tv mount|tv bracket|monitor arm|monitor stand|wall mount", ""),
    ("ريموت|ريموت كنترول|جهاز تحكم عن بعد|جهاز التحكم عن بعد|remote control|remote", ""),
]
# brand and model words: the same name, not the maker's whole range ("redmi" isn't every Xiaomi)
NAMES: list[tuple[str, str]] = [
    ("رجالي|رجالى|للرجال|رجال|men|mens|men's|for men|gents", ""), ("حريمي|حريمى|نسائي|نسائية|للنساء|للسيدات|سيدات|بناتي|women|womens|women's|woman|ladies", ""),
    ("اطفال|للاطفال|الاطفال|طفل|kids|kid|children|children's|childrens|junior", ""), ("بيبي|مواليد|رضع|للرضع|baby|babies|newborn|infant", ""),
    ("اسود|سوداء|سودا|black", ""), ("ابيض|بيضاء|بيضا|white", ""), ("احمر|حمراء|حمرا|red", ""), ("ازرق|زرقاء|زرقا|blue", ""), ("اخضر|خضراء|خضرا|green", ""),
    ("اصفر|صفراء|صفرا|yellow", ""), ("وردي|بينك|بمبي|روز|زهري|pink", ""), ("بنفسجي|موف|purple|violet", ""), ("رمادي|رصاصي|جراي|gray|grey", ""), ("فضي|سيلفر|silver", ""),
    ("ذهبي|دهبي|جولد|gold", ""), ("بني|brown", ""), ("كحلي|navy", ""), ("بيج|beige", ""), ("برتقالي|اورانج|orange", ""),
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
    ("تي بي لينك|tp-link|tplink|tp link", ""), ("انستا 360|انستا360|insta 360|insta360", ""), ("اسكرينة|شاشة حماية|شاشات حماية|سكرينة|اسكرينات|سكرينات|اسكرينه|واقي شاشة|واقي الشاشة|screen protector", "حماية شاشة|حماية الشاشة|حماية للشاشة|سكرين|tempered glass|زجاج مقوى"),
    ("دراع تحكم|ذراع تحكم|يد تحكم|يد التحكم|وحدة تحكم|دراع|controller", "ذراع&بلايستيشن|dualsense|دوال سينس|dualshock"), ("جارمن|جارمين|garmin", ""), ("امازفيت|أمازفيت|amazfit", ""),
    ("برو ماكس|بروماكس|pro max|promax", ""), ("برو بلس|pro plus|pro+", ""), ("برو|pro", ""), ("ماكس|max", ""),
    ("الترا|ألترا|أولترا|اولترا|التره|ultra", ""), ("بلس|plus", ""), ("لايت|lite", ""), ("ميني|mini", ""),
    ("فولد|fold", ""), ("فليب|flip", ""), ("نوت|note", ""), ("ايدج|إيدج|edge", ""), ("نوفا|nova", ""),
    ("هوت|hot", ""), ("سمارت|smart", ""), ("سبارك|spark", ""), ("كامون|camon", ""), ("ماجيك|magic", ""),
    ("اير|إير|air", ""), ("تورينو|torino", ""), ("واتش|ووتش|watch", ""), ("انفرتر|إنفرتر|inverter", ""),
]

# what people in Egypt say for a thing, and what the stores write: "ازازة مية" is a "زجاجة مياه". Only words that mean the
# same: "بطانية" isn't "لحاف". The second column is read one way ("شراب" finds "جوارب", but socks aren't looked for as a drink)
WORDS: list[tuple[str, str]] = [
    ("كورة|كوره|كرة|كور", ""), ("ازازة رضاعة|زجاجة رضاعة|ببرونة|رضاعة اطفال", ""), ("ازازة|قزازة|زجاجة|ازايز|زجاجات", ""), ("مية|ميه|مايه|مياه|ماء", ""),
    ("شراب|شرابات", "جوارب|جورب"), ("جوارب|جورب", ""), ("جزمة|جزمه|حذاء|احذية", ""), ("شبشب|شباشب|سليبر", ""), ("طاسة|طاسات|مقلاة|مقالي", ""),
    ("مخدة|مخدات|وسادة|وسائد|خدادية", ""), ("مراية|مرايات|مرآة|مرايا", ""), ("لمبة|لمبات|مصباح|مصابيح", ""), ("كوباية|كوبايات|كوب|اكواب", ""),
    ("ترابيزة|ترابيزات|طربيزة|طاولة|طاولات", ""), ("ملاية|ملايات|ملاءة|ملاءات|شرشف", ""), ("دولاب|دواليب|خزانة ملابس|دولاب ملابس", ""), ("جوانتي|جوانتيات|قفازات|قفاز", ""),
    ("معلقة|معالق|ملعقة|ملاعق", ""), ("سكينة|سكين|سكاكين", ""), ("فوطة|منشفة|مناشف", ""), ("تيشيرت|تيشرت|تي شيرت|تى شيرت|تشيرت", ""), ("بلوفر|كنزة", ""),
    ("عروسة لعبة|عروسة اطفال|دمية", ""), ("عربية اطفال|عربة اطفال|عربيات اطفال|stroller", ""), ("عربية|عربيات|للعربية|عربيه", "سيارة|سيارات|للسيارة"), ("سيارة|سيارات|للسيارة", "للعربية"),
    ("شنيور|دريل", ""), ("مزيل عرق|مزيل العرق|ديودرنت|ديودورانت|deodorant", ""), ("شامبو|شامبوه|شامبوهات|shampoo", ""), ("شرشوبة|ممسحة|mop", ""), ("جردل|دلو", ""),
    ("مصفى|مصفاة|مصفاية", ""), ("شماعة|شماعات|علاقة ملابس|علاقات ملابس", ""), ("كبشة|مغرفة", ""), ("ضهر|ظهر", ""), ("كشكول|كراسة|دفتر|كشاكيل|دفاتر", ""),
    ("استيكة|استيكه|ممحاة", ""), ("سبت زبالة|باسكت زبالة|سلة زبالة|سلة مهملات|صندوق زبالة|صندوق قمامة", ""), ("بنطلون|بنطال|بناطيل", ""), ("صينية|صنية|صواني", ""),
    ("ولاعة|قداحة", ""), ("شمسية|شمسيات|مظلة", ""), ("جاكيت|جاكت|جاكيتات", ""), ("برطمان|مرطبان", ""), ("حلق|قرط|اقراط", ""), ("سجادة|سجاد|سجاجيد", ""), ("ستارة|ستاير|ستائر", ""),
    ("لعبة|لعب|العاب", ""), ("شنكل|خطاف|علاقة حائط", ""), ("طفاية|منفضة سجائر", ""),
]

# names that mean something else too. The first ~10 words of a title with one of these are not the thing itself, unless
# the search says that word as well: "خلاط" is a blender ("خلاط حمام" still finds the taps), "تابلت" isn't vitamin tablets.
NOT_IT: dict[str, str] = {
    "ريموت": r"جراب|غطاء|حامل|لعبه|سياره|طائره|هليكوبتر|درون|drone|car(?![a-z])|toy|مروحه|لمبه|led|cover|case|سخان|دفايه|فانوس|شريط|كاميرا|نجفه|كرسي",
    "حامل شاشة": r"موبايل|هاتف|سياره|laptop|لابتوب|تابلت|tablet|صينيه|ضغط الدم|حلاقه|سماعه|phone",
    "ديب فريزر": r"tupperware|mates|علبه|bag|اكياس|container|label",
    "جراب": r"smart ?watch .{0,30}case with|(?<![a-z])gps(?![a-z])|cellular|(?:alumin\w*|titanium|steel|resin|black|gold|silver) case with|drain|book cover",
    "فرن": r"خشب|حطب|casserole|كسرول|crisper|مقاوم للفرن|للاستخدام في الفرن|صاج|طبق|pan(?![a-z])|طاجن|صينيه|صواني|قفل|قفاز|جوانتي|mitts?|tray|dish|منظف|cleaner|thermometer",
    "مبرد مياه": r"لعبه|cat |feeder|toy",
    "زيت": r"مشط|فرشاه|فلتر زيت|طفايه|شعله|شمع|لوحه|قمع|رشاش|بخاخ|زجاجه|sprayer|dispenser|موزع",
    "عصارة": r"ثوم|موب|شرشوبه|هراسه|مساحه|ممسحه|mop",
    "ثلاجة": r"مفتاح|لوحه|منظم|علبه|مغناطيس|magnet|لمبه|ازاله|شماعه|معطر|مفرش|ملصق|ستيكر|dispenser|موزع مياه|مبرد مياه|رحلات|سياره",
    "تكييف": r"صحراوي|ميني تكييف|محرك|شنطه|رشاش|تنظيف|سبراي|spray|كباستور|فريون|مواسير|دايو|لانوس|متوافق|للشعر|لشعر|سبا |غطاء|ريموت|خدمه|صيانه|فلتر|cooler|سياره",
    "ميكروويف": r"حاويه|حاويات|عبوه|عبوات|وجبات|كيس |البطاطس|bags|قفل|lock|حصيره|غطاء|طبق|اطباق|علبه|حافظ|container|dish",
    "خلاط": r"دورق|jar(?![a-z])|كوتشه|جلده|غطاء|كوبلن|قاعده خلاط|ترس|blade|شفره(?! )|شفرات خلاط|سكينه|سكين |قلب خلاط|عمود |وعاء خلاط|عجين يدوي|دوار من|مياه|حوض|حمام|دش|صنبور|حنفي|بطاري|مكياج|ميكب|بيوتي|سيليكون|سليكون|سيلكون|نسكافيه|رغوه|للقهوه|لبن|خفق|faucet|"
            r"beauty|makeup|shower|basin|sink|tap(?![a-z])|froth|milk",
    "لابتوب": r"internal keyboard|لوحه مفاتيح|charger|شاحن|ميكروفون|بطاريه لاب|شاشه لاب|مفصل|hinge|ستاند|حقيبه|شنطه|^شاحن|cooler|cooling|claro macbook|henko|sleeve|macbook.{0,40}(?:case|cover)(?![a-z])|ماوس|mouse|قرص صلب|مروحه|سماعات|microphone|cooling|connector|مكتب|محطه عمل|طاوله|وسيط تخزين|بوسيط|(?:(?<![a-z])[a-z]?\d{4}[a-z]? ){3}|hard ?shell|شيل|^رام|ستيكر|شاشه حمايه|sticker|^هارد|^ram(?![a-z])|باور بانك|power ?bank",
    "ماك بوك": r"ستيكر|sticker|hub|shell|clear\)|claro|هب ",
    "كاميرا": r"بور كاميرا|سلك كاميرا|باور كاميرا|^شنط|شنط |سينسس|^عدسه|حامل كاميرا|ملحقات|سيلفي|camera baby|junction box|برايمر|عدسات|حقائب|حقيبه|شنطه|power supply|ادابتور|tempered|protector|مايك|ميكروفون|microphone|جاك|bnc|عدسه الكاميرا|حامي|ترايبود|tripod|lens protector",
    "كاميرا مراقبة": r"^سلك|سلك كاميرا|لوحه تحذير|sticker|مايك|ميكروفون|جاك|bnc|كابل|cable|power supply|ادابتور|microphone|hard",
    "برفان": r"منظف|ملمع|شمع|فواحه|مبخره|شاور|شامبو|زجاجه رش|زجاجات|زجاجه بخاخ|فارغ|اعاده التعبئه|لاعاده|refill|atomi|car perfume|سياره|معطر|air freshener|empty",
    "شاشة كمبيوتر": r"كارت|riser|selfie|blood|pressure|oximeter|heart|baby|pin(?![a-z])|laptop monitor|car |rear|ضغط الدم|نبض|baby|mount|stand|arm(?![a-z])|"
                    r"light ?bar|حامل|ذراع|sleep",
    "شاشة تلفزيون": r"كارت|قلم|فانوس|سكاتش|موبايل|هاتف|تليفون|blanket|بطانيه|كشاف|كابل|cable|سلك|ساوند|نظاره|سماعه|راديو|خرم|دريل|عداد|ميزان|ترمومتر|جهاز تحكم|العاب محمول|(?<![a-z])r36|ساعه|console|game ?stick|unit|وحده|ترابيزه|حامل|ريموت|remote|mount|bracket|receiver|رسيفر|tv ?box|تي في بوكس|"
                    r"tv ?stick|اسكرين|حمايه",
    "دراجة": r"فخار|مداليه|ميداليه|ميشلان|اضاءه|شورت|كاوتش|جرس|بنطلون|سرج|شنطه|حقيبه|نموذج|مجسم|bike neck|t-shirt|شبك|متوسيكل|موتوسيكل|البطن|تدوير|تمارين|رفرف|سلسل|ربط العجل|قياده|قناع|مرايا|مرايه|مراه|نظار|بيتزا|تقطيع|خوذ|قفل|زيت|نوابض|حامل|قياده|ضوء|كشاف|جراب|قفاز|منفاخ|helmet|lock|light|glove|"
             r"mirror|holder|pump|oil|lifebuoy|تحكم|مقود|جنزير|كرسي|غطاء|رافعه",
    "سكوتر": r"astronaut|عجله سكوتر|كاوتش|مجسم|handlebar|استك|خوزه|خوذه|switch|charger|شاحن|motul|زيت|مقبض|عروسه|دميه|قطع|holder|حامل|oil|battery|بطاريه|toy|شنطه",
    "مكواة": r"chelat|fertil|سماد|حديد مخلبي|extension|straightened|wiper|supplement|tablets|capsule|شعر مستعار|مساحه|\d ?mg(?![a-z])|شوز|واقي|iron-on|iron mind|nails|transfers|تمرين|حامل|(?<![a-z])wall iron|شعر|فرد|تجعيد|لحام|بيبي ليس|ruler|مسطره|hair|curl|solder|سيليكون لمكواه|straightener|طاوله|ترابيزه|golf",
    "سماعة": r"غطاء سماعه|غطاء للسماعه|وسائد سماعه|سلسله|اشرطه مغناطيسيه|حجر|بطاريه سماع|battery for|طبيه|طبي |stethoscope|جراب|كفر|موزع|حامل|stand",
    "ايربودز": r"جراب|كفر|case for|cover",
    "كيبورد": r"keychain|ميداليه|clicker|ملصق|ستيكر|sticker|موسيق|بيانو|piano|اورج|cleaning|تنظيف|غطاء|cover",
    "ماوس": r"dorco|gillette|جيليت|\d موس|ديسبلاي بوكس|ماوس باد|ماوسباد|باد ماوس|لوحه ماوس|mouse ?pad|mouse ?mat|موس حلاق|حلاقه|شفره|شفرات|مصيده|lint|desk ?mat|جل مريح",
    "فلاشة": r"بلوتوث|واي فاي|واى فاى|wifi|wi-fi|bluetooth|قارئ|reader|محول",
    "عجانة": r"بيض|keychain|ميداليه|عجان ستانلس|عجان استانلس|بوله|طبق|يدوي|stir ?bar|stirrer|magnetic|amplifier|audio|dj(?![a-z])|coffee|milk|medstar|رغوه|رمل|cement|اسمنت|دهان|paint",
    "حفاضات": r"كريم|cream|rash|مناديل|wipes|شنطه|حقيبه|سله",
    "مرتبة": r"مسبح|عوام|دفايه سرير|رافع|للقطط|للكلاب|سباحه|عائمه|حامي|ملاءه|واقي|غطاء|رافعه|منظمه|protector|شاطئ|حمام السباحه|لمراتب",
    "غسالة أطباق": r"^\W*(?:[a-z]+ )?باب|door|رف |وصله|خرطوم|cleaver|knife|finish|اقراص|tablet|ملح|salt|rinse|سكين",
    "غسالة": r"ضغط|كاوتش|باب |لغسال|مسحوق|اقراص|سائل|مسدس|مكياج|فرش |اكواب|الاكواب|كوبايات|usb|حنفيه|خرطوم|سيارات|سياره|car wash|pressure washer|cleaver|safe|صغيره محموله|قاعده",
    "مكنسة": r"موصل|انبوب|مفتاح|يد استيل|مقبض|مكنسه يد(?![\u0621-\u064a])|مجرفه|ممسحه|مساحه|جاروف|جاروفه|ميكروفايبر|ناعمه|يدويه للارض|فرشاه|hose|سيليكون|قش|broom|dustpan|كيس|اكياس",
    "مروحة": r"محرك|موصل|طبله|حزام|el fan|ذباب|الحشرات|تركيبات|ريشه|تصميم مضغوط|شبكه مروحه|موتور|مكثف|كباستور|capacitor|paint|brush|rack fan|مقعد|مشبك|يواس بي|سياره|مكتب متنقل|مروحه يد|يدويه|قابله للطي|محمول|للهواتف|شواء|للنار|موبايل|usb|لاب توب|لابتوب|cpu|case fan|argb|rgb|portable|handheld|صغيره|ميني|mini",
    "ايباد": r"ل ايباد|لجهاز|origami|pipetto|قلم|pencil|keyboard|كيبورد|audio|interface|mouse|ماوس|هب |hub|موزع|case|جراب|استاند|stylus",
    "ابل واتش": r"band|strap|link|bracelet|سوار|حزام|استيك|جراب|واقي|case|charger|شاحن|protector",
    "ساعة ذكية": r"mesh|steel band|self-adjustable|watch band|loop(?! .*gps)|starp|protector|سكرين|strap|band for|سوار|حزام|استيك|شاحن|قاعده|حلقه|جراب",
    "راوتر": r"ls10\d|ls100|sg10\d|sf10\d|سويتش|switch(?![a-z])|للخشب|بنطه|كعب|قلم|سنون|rotring|صندوق|تخزين|حامل|ups|tl-wn|power",
    "مكنة حلاقة": r"nail|اظافر|ظفر|شاحن|كابل|زيت",
    "كنبة": r"مصد|للنفخ|لاصق|رجل كنب|اغطيه|غطاء|غطا|cover|blanket|بطانيه|صينيه|مقعد دعم|غطاء|كفر|مفرش|cover|لازاله|وبر|طقم 2",
    "بوتاجاز": r"رحلات|غطاء|منظف|حاميه|ورق|pressure cooker|rice cooker|فرشاه",
    "سخان مياه": r"مج |مجات|حقيبه|بعين|لتسخين وتحضير|الاطعمه|دفايه|طهي|طبخ|سطح|لحام|شمع|رضاع|ببرون|طعام|لانش|تخييم|دكان|stove|food|bottle|wax|موقد|تصميم خشبي|hot ?plate|بلاطه|بوتاجاز|عينين|رضاع|ببرون|حمام السباحه|شمع|اكواب|كوب|ادابتور|محول|حجاره|بطاري",
    "دفاية": r"سكارف|كوفيه|scarf|وشاح|ايشارب|جوارب|شراب|رقبه|للتزلج|bean|قدم|زجاجه|water heater|مياه|food|ساعه|بطانيه",
    "تابلت": r"keyboard|folio|audio|interface|usb ipad|كارت صوت|قلم|protector|applicator|ترايبود|tripod|مبدد|coated|حامل|شاحن|جراب|cooler|لالموبايلات|تبريد|سكرين|موزع|drawing|رسم|كتابه|writing|هب |hub|origami|pipetto|servings|\d+ ?(?:tablets?|tabs?)(?![a-z0-9])|\d ?mg(?![a-z])|mcg|capsule|قرص|اقراص|كبسول|كتابه|للرسم|ورسم|رسم lcd|lcd writing|vitamin|"
              r"supplement|muscle|omega|dishwasher",
    "طابعة": r"راس الطباعه|تنظيف|شريحه|شريط|شريط ملصقات|شرائط|ملصقات الطابعات|label tape|ورق|حبر|خرطوش|toner|paper|اظافر|ختامه|ختم|filament|فيلمنت|خيوط|حبر|cartridge|toner|تونر|ink bottle|ورق|paper|pen ",
    "شفاط": r"مفتاح|mouse|keyboard|ماوس|كيبورد|مج |مجات|ريشه|combo|بشفاط|وشفاط|زجاجه|لحام|قصدير|انف|nasal|لبن|حليب|ثدي|breast|solder|شفاطات|مشروبات|استخدام مره|شرب|قشات|شاليمو|شالمو|straw|ثدي|حليب|pump|مساحه|سياره|صدر|زجاج|كوب|كوباي|hoodie|neighborhood|قهوه|اسفنج|livelihood|childhood",
    "غلاية": r"bell|كنكه|فرشاه",
    "سشوار": r"دفيوزر|موزع|ناشر|ملحقات|diffuser|حامل|منشفه|فوطه|قبعه|غطاء",
    "كوتشي": r"خلاط|كوتشه|كوتشينه|socks|شراب|كروت|رباط|منظف|cleaner|laces",
    "كرسي": r"مخده|الفوم الذاكره|من الفوم|مخدع|غطاء|سجاده|cover|mat(?![a-z])|عجلات كرسي|خاتم|مرحاض|حمام|سلم|غطاء|اغطيه|دعامه|مسند|وساده|سياره|cushion|cover|ايه الكرسي|اية|لعبه",
    "شاي": r"ملعقه|ملاعق|غلايه|كوب|ابريق|براد|مصفاه|spoon|cup|kettle|tree|صينيه|مج ",
    "قهوة": r"تقشير|scrub|ماكينه|مطحنه|كوب|machine|maker|grinder|tamper|فلتر|filter|stirrer|disposable|ماكينه|مكنه|كوب|ابريق|مطحنه|كنكه|غلايه|سخان|maker|machine|grinder|mug|cup|carafe|كاتل|ترابيزه|طاوله|table|فلتر|filter|مج |خلاط|مضرب|معطر|اله ",
    "شوكولاتة": r"بسكويت|قالب|mold|mould|بخور|حليب|لبن|مرطب|lip|شامبو|كريم|cream|قالب سيليكون|صبغه|لون",
    "شاحن": r"3500 ?وات|مشترك|فيشه مصر|بابره|باطفال|حشرات|شاحنه|لعبه|حلاقه|بطاريات|بطاريه|للحجاره|حجر|مروحه|battery charger",
    "هارد ديسك": r"intel core|انتل كور|vivobook|ryzen|رايزن|core ultra|كور i|core i|معالج|gelatin|capsul|candy|كبسول|hard ?wood|hard wax|شيل|shell|ماك بوك|macbook|كادي|caddy|enclosure|هيكل|غلاف|cable|كابل|case|جراب|مفك|harden|محول|rock|hat(?![a-z])|cover",
    "باور بانك": r"كابل|جراب|لمبات|حامل",
    "توستر": r"خبز توست|bags|اكياس",
    "مفرمة": r"صانع كبه|اداه كبه|مبشره|قوالب|قالب|وعاء|لكبه|lathe|سلاح|knife|سكين|slicer|ثوم|هراسه|molokhia|ملوخيه|سداسيه|one piece|motor|شفره",
    "قلاية هوائية": r"صينيه|حاويات|اواني|ورق|بطانه|liner|paper|accessor|ورق|سيليكون|سليكون|قوالب|قالب|liner|paper|ملحقات|طقم|رف |basket",
    "ماكينة قهوة": r"pitcher|منظف|descal|كبسولات|حامل|فلتر",
    "واقي شمس": r"زجاج|سياره|غطاء|شماعه|شمسيه|ملابس",
}
# "بلايستيشن 5": the console, not its games and controllers (when there are consoles)
CONSOLE = re.compile(r"console|كونسول|جهاز العاب|سليم|slim|نحيل|digital|ديجيتال|رقمي|تيرا|[125]\s?tb|825|500 ?(?:gb|جيجا)|disc|استيراد|series [xs]|سيريس")
NOT_CONSOLE = re.compile(r"دوال ?سينس|dual ?sense(?! .*console)|dual ?shock|microphone|ميكروفون|hard drives?|تخزين خارجي|external|disc drive|disk drive|converter|محرك|محول|^\W*(?:sony |سوني |microsoft |xbox |generic |\w+ )?(?:لعبه|يد تحكم|وحده تحكم|وحده تخزين|ذراع|دراع|عجله|بطاقه|شحن|شاشه|"
                         r"سماعه|حامل|قاعده|مروحه|جلد|جهاز التحكم)|portal|بورتال|(?<![a-z])vr|في ار|نظاره|wheel|ssd|nvme|هارد|skin|ستيكر|"
                         r"sticker|charg|شاحن|cover|غطاء|جراب|case|كابل|cable|اونلاين|رصيد|gift card|vita|ps3|headset|لبلاي|للبلاي|لجهاز|for ps|"
                         r"for play|for xbox|gamepad|grips?(?![a-z])|cooling|stand(?![a-z])|حزمه عبر|سي دي لعبه|edition(?<!digital edition)(?<!disc edition)")
_CONSOLES = ("بلايستيشن 5", "بلايستيشن 4", "بلايستيشن", "اكس بوكس")

# a size with its unit, however it is written: canonical name -> what may follow the number
UNITS: dict[str, str] = {
    "kg": r"كيلو ?جرامات|كيلو ?جرام|كيلو(?! ?(?:وات|واط))|كجم|كج|كغم|kgs|kg|kilo",
    "inch": r"بوصات|بوصه|بوصة|انش|إنش|inches|inch|\"|''|″|”",
    "hp": r"احصنه|حصان|hp",
    "tb": r"تيرا ?بايت|تيرابيت|تيرا|ترا|tb",
    "gb": r"جيجا ?بايت|جيجا ?بايب|جيجا ?بيت|جيجا|جيجة|gb|gega|giga",
    "liter": r"لترات|لتر|liters|liter|litres|litre|ltr|l",
    "watt": r"وات|واط|watts|watt|w",
    "burner": r"شعلات|شعله|عيون|عين|burners|burner",
    "mah": r"مللي ?امبير|ملي ?امبير|مللي|امبير|mah",
}
_NUMBER = r"(?<![\d.a-z])(\d{1,5}(?:[.,]\d{1,2})?)"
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
    word: bool = False         # an everyday name (WORDS): no maker, and no kind with checks of its own
    asked: str = ""
    group: int = -1            # which row of the dictionary


def _both(name: str) -> bool:
    """"قلاية&هوائية": both words, anywhere. ("black & decker" is a name.)"""
    return "&" in name and " & " not in name


def _groups():
    out = []
    for table, thing in ((THINGS, True), (NAMES, False), (WORDS, False)):
        for spell, wider in table:
            names = list(dict.fromkeys(norm(w).strip() for w in spell.split("|") if w.strip()))
            more = [norm(w).strip() for w in wider.split("|") if w.strip()]
            out.append((names, names + [w for w in more if w not in names], thing))
    return out


GROUPS = _groups()
_FIRST_WORD = len(THINGS) + len(NAMES)
# spelling -> its group (the first group that lists it), longest first so "غساله اطباق" wins over "غساله"
_WHERE: dict[str, int] = {}
for _i, (_names, _all, _thing) in enumerate(GROUPS):
    for _n in (n for n in _names if not _both(n)):
        _WHERE.setdefault(_n, _i)
_PHRASE = re.compile(r"(?<![0-9a-z\u0621-\u064a])(?:وال|بال|لل|ال)?(" +
                     "|".join(re.escape(w) for w in sorted(_WHERE, key=len, reverse=True)) +
                     r")(?![0-9a-z\u0621-\u064a])")
# "iphone17", "ايفون17", "a57256": a dictionary name written against its number
_GLUED = re.compile(r"(?<![0-9a-z\u0621-\u064a])(" + "|".join(
    re.escape(w) for w in sorted((n for ns, _, t in GROUPS if not t for n in ns if len(n) >= 4 and " " not in n and not _both(n)),
                                 key=len, reverse=True)) + r")(\d{1,3})(?![0-9])")


_NOT_IT = {_WHERE[norm(k)]: re.compile(norm(rx)) for k, rx in NOT_IT.items()}
_CONSOLE_GROUPS = {_WHERE[norm(k)] for k in _CONSOLES}


def kind_of(i: int) -> Alts:
    """Row i of the dictionary, as a search for it would have it."""
    a = Alts(GROUPS[i][1])
    a.bound, a.thing, a.asked, a.group = True, GROUPS[i][2], GROUPS[i][0][0], i
    return a


def is_console(kind) -> bool:
    return getattr(kind, "group", -1) in _CONSOLE_GROUPS


# no such thing costs less: what does is a part, a toy or a mistake
_LEAST = {_WHERE[norm(k)]: v for k, v in {
    "ميكروويف": 1500, "غسالة": 900, "خلاط": 250, "ثلاجة": 3000, "غسالة اطباق": 6000, "تكييف": 6000, "بوتاجاز": 1200, "لابتوب": 2500,
    "ديب فريزر": 4000, "سخان مياه": 700, "مكواة": 150, "شفاط": 500, "عجانة": 400, "شاشة تلفزيون": 1500, "شاشة كمبيوتر": 900, "تابلت": 1500,
    "فرن": 900, "هارد ديسك": 250, "مرتبة": 600, "كنبة": 1200, "دراجة": 900, "طابعة": 500, "توستر": 400, "ماكينة قهوة": 300, "مبرد مياه": 1500,
    "قلاية هوائية": 900, "كاميرا": 150, "مكنسة": 100, "سشوار": 120, "باور بانك": 120, "ايباد": 8000, "ماك بوك": 9000, "راوتر": 300, "مروحة": 90, "ساعة ذكية": 90,
    "بلايستيشن 5": 15000, "بلايستيشن 4": 5000, "ابل واتش": 3000}.items() if norm(k) in _WHERE}


def least(kind) -> int:
    return _LEAST.get(getattr(kind, "group", -1), 0)


def something_else(title: str, kind, query: str = "") -> bool:
    """A normalised title that has the kind's name but is another thing: a bathroom tap for "خلاط" (a blender)."""
    i = getattr(kind, "group", -1)
    head = " ".join(title.split()[:10])
    if i in _CONSOLE_GROUPS:
        if "controller" in title and not re.search(r"console|digital|slim|disc", title):
            return True
        return not CONSOLE.search(title) or bool(NOT_CONSOLE.search(title))
    rx = _NOT_IT.get(i)
    return bool(rx and rx.search(head) and not rx.search(query))


def split_glued(text: str) -> str:
    """'ايفون17 بروماكس' -> 'ايفون 17 برو ماكس'."""
    text = re.sub(r"(?<![\u0621-\u064a])(ال)?[اآ]ي فون", "ايفون", text)       # before "فون" is dropped as a filler word
    return _GLUED.sub(r"\1 \2", text).replace("بروماكس", "برو ماكس").replace("promax", "pro max")


def things(text: str) -> tuple[list[Alts], str]:
    """The dictionary's words in a normalised query, in order, and what is left of it."""
    out = []

    def take(m: re.Match) -> str:
        names, every, thing = GROUPS[_WHERE[m.group(1)]]
        a = Alts(every)
        a.bound, a.thing, a.asked, a.group = True, thing, m.group(1), _WHERE[m.group(1)]
        a.word = a.group >= _FIRST_WORD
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
        num = r"(?<!\d/)(?<!\d-)(?<!\d / )(?<!حتي )" + num      # "55/65 بوصة": the price is that of the 55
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
        a.rx = re.compile(r"(?<![\d.])(?<!\d/)(?<!\d / )(?<!حتي )" + re.escape(n) + (r"0?" if "." in n else r"(?:[.,]0+)?") + r"(?!\d|[.,]\d)")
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
