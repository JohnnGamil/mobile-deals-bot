"""What a title is about is what it begins with. "كرة قدم" was answered with a water bottle shaped like one, "رأس دش" with a
brush that cleans it and "زجاجة مياه" with another: every word was there, but the title was the name of something else.
Dictionary things (spellings.THINGS) have their own check (arname.is_kind); this one is for every other name."""
from __future__ import annotations

import re

# what shops' Arabic titles begin with (counted over 100,000 of them), without makers' names
NOUNS = frozenset("""
جراب حامل لعبه شاشه غطاء حقيبه كابل سماعه ثلاجه حذاء فرشاه ساعه بنطلون مروحه شاحن زيت زجاجه منظم كرسي كريم مكنسه محول غساله سوار مصباح شريط قلم موقد مكواه
بخاخ حافظه فستان جاكيت كاميرا لابتوب منظف شامبو قميص بوتاجاز خلاط شنطه حزام قفازات مسطح صندوق سماعات طابعه ماوس سويت شورت وساده شفاط مناديل سخان لوحه ميزان
مبرد احذيه مسدس فرن تلفزيون قبعه واقي معطر موزع فلتر مقص تيشيرت عطر حفاضات تكييف مفتاح بطاريه طاوله صينيه ستاره جوارب سله مكمل قهوه مزيل مضخه كوب كره قفل قالب
لوح سجاده ورق صندل قناع كبسولات طعام مسحوق كشاف شمعه سرير مرتبه خاتم نظارات اقراص طوق سلسله راديو ستره مضرب معجون مكبر عصا شاي مطحنه ميكروفون بطاقه بلوفر طبق
معطف شراب بنطال كتاب محفظه عصاره سياره مشترك عبايه دفايه وعاء بلوزه ميكروويف غسول مساحه بدله قطاعه بوتجاز هارد اغطيه مقلاه اضاءه قاعده حوض جوانتي بودره بلسم
ممسحه قلاده عربه ملابس خزنه بيت خرطوم تابلت ذراع سكوتر بطاريات شوايه مكيف دميه بوت سلم نظاره مريله هودي وصله كنزه سروال مفرش مظله دعامه مشايه مفرمه فواحه زينه
ترنج شمع بطانيه فانوس خطافات حبل راوتر مقبض مجفف لوشن تانك لاصق مراه عجان مشبك صانعه غلايه ماسك كارت عباءه سيروم مشط منشفه حليب حلق ترابيزه كرات كمبيوتر مكبس
كيبورد حجر خمار مرطب شفرات مطرقه كبه اباجوره علاقه ميداليه تليفون طلاء قلايه عجله مسند ملصقات مدلك دبوس دواسه كارديجان سلك قفص سكينه لمبه بازل ممحاه حصيره
خزانه حله مقعد شبكه واقيات دفتر مفك مكرونه مشابك فوط شباشب سكين عقد وسادات منشار سبراي اطباق شورتات برطمان مصفاه ملقط سكر اسدال ببرونه شجره شماعه رمل مغرفه
مايوه ارز ملصق باروكه كاب عوامه بيجاما سالوبيت شفره خيط لحاف لاصقات لاصقه ابريق فرش زخرفه حقائب مقاعد زجاجات اكواب قوالب ستائر اداه درج رف ستيكر استيكر ملمع
مسامير مسمار براغي حمايه مانع عازل تمثال مجسم لوحات صوره برواز اطار ادوات منفضه مفاتيح ربطه توكه مناكير صبغه صابون جل جيل ماسكرا روج احمر حفار صواني معلقه ملعقه قلاب بطاقات زحليقه طبله لوحات كتيب فيلم شماعات مثبتات مثبت مفصلات مفصله مقابض نجوم سداده سدادات اقفال
""".split())
_WORD = re.compile(r"[\u0621-\u064a]+")
_FOR_ITS_CARE = re.compile(r"^(?:لتنظيف|لتلميع|لتعليق|لتخزين|لحفظ|لغسيل|لغسل|لتغليف|لاصلاح|لحمايه|لتركيب|لتزيين|لتثبيت|لباب|لابواب)$")      # "مناديل لتنظيف الحقائب": wipes
_FIXED = re.compile(r"^(?:وال|بال|ال|و)(?=[\u0621-\u064a]{3})")
_QUALITY = re.compile(r"(?:يه|ي|ات|ه الحجم)$")              # "لاسلكيه", "رجالي": said anywhere in the title


def _bare(w: str) -> str:
    return _FIXED.sub("", w)


def _in(word: str, group) -> bool:
    from .catalog import _group_in
    return word in group or _bare(word) in group or _group_in(" " + word + " ", group)


def only_it(rows: list, query: str, terms: list, checked: bool = False) -> list:
    """Without the titles that are about another thing, when there are enough that are about this one."""
    from .catalog import normalize_text
    words = [w for w in _WORD.findall(normalize_text(query)) if len(w) > 1]
    if not words or not rows or re.match(r"\s*[a-z0-9]", normalize_text(query)):
        return rows
    plain = [g for g in terms if getattr(g, "rx", None) is None]
    first = next((g for g in plain if _in(words[0], g)), None)
    if first is None or getattr(first, "bound", False) and not (getattr(first, "thing", False) or getattr(first, "word", False)):
        return rows                                        # a maker, a colour: anywhere
    second = None
    if len(words) > 1 and not _QUALITY.search(words[1]):
        second = next((g for g in plain if g is not first and _in(words[1], g) and (getattr(g, "word", False) or not getattr(g, "bound", False))), None)
    about, near, arabic = [], [], 0
    for r in rows:
        title = _WORD.findall(r["norm"])
        if len(title) < 2:                                 # an English name
            about.append(r)
            near.append(r)
            continue
        arabic += 1
        at = next((i for i, w in enumerate(title[:9]) if _in(w, first) and not re.match(r"لل", w)), None)
        if at is None and " " in max(first, key=len):      # a name of two words: "باور بانك"
            at = 0 if _in(" ".join(title[:7]), first) else None
        if at is None or not checked and any(_bare(w) in NOUNS and not any(_in(w, g) for g in terms) for w in title[:at]):
            continue
        if any(_FOR_ITS_CARE.match(w) for w in title[max(0, at - 3):at]):
            continue
        about.append(r)
        if second is not None and any(_in(w, second) for w in title[at + 1:at + 4]):
            near.append(r)
    own = lambda found: sum(len(_WORD.findall(r["norm"])) >= 2 for r in found)
    if second is not None and own(near) >= 3 and own(near) >= 0.35 * max(1, own(about)):      # one name: "حوض سمك", "كرسي مكتب"
        return near
    if not about and _bare(words[0]) in NOUNS:             # "كابل سامسونج 60 وات": only a box to keep one in
        return []
    return about if own(about) >= 3 else rows


_SIZE = re.compile(r"(?<![\d.])(\d{2,3})(?:\.\d+)? ?(?:بوصه|بوصات|انش|inch(?:es)?|in(?=\s))(?![a-z\u0621-\u064a])")


def that_size(rows: list, query: str) -> list:
    """"شاشة سامسونج 32": not the 27 inch one whose model is called S32."""
    from .catalog import normalize_text
    asked = re.findall(r"(?<![\d.a-z])(\d{2,3})(?:\.\d+)?(?![\d.]*[a-z])", normalize_text(query))
    if len(asked) != 1:
        return rows
    want = int(asked[0])
    if not 19 <= want <= 115:
        return rows
    return [r for r in rows if not (said := [int(x) for x in _SIZE.findall(r["norm"])]) or any(abs(x - want) <= 1 for x in said)] or rows
