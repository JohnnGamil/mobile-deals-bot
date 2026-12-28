"""Says plainly what a product is for, when its name doesn't.

Jumia's Arabic names are machine translations that often lose the one thing that matters: "تيل فرامل خلفية للسيارة" is for
a Chery Speranza, "طقم أغطية عيون VR" is a cover for the Oculus Quest. The English words in the product's own link still
say it (.../rear-brake-pads-for-chery-speranza-516-...). Only a known car, device or appliance after "for" counts, and
only when the name itself doesn't already say it: nothing is guessed.
"""
from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import urlsplit

# after "for": what the thing goes with. (words, how it reads, "the thing itself" for "it isn't the ...", Arabic spellings)
_CARS = {"toyota": "تويوتا", "hyundai": "هيونداي|هيونداى|هونداي|هوانداي|هواندى|هيواندي", "kia": "كيا", "nissan": "نيسان", "chevrolet": "شيفروليه|شفروليه|شيفورليه",
         "bmw": "بي ?[اإ]م|بى ?[اإ]م", "mercedes": "مرسيدس", "benz": "مرسيدس|بنز", "volkswagen": "فولكس", "vw": "فولكس", "audi": "اودي|أودي|اودى", "skoda": "سكودا",
         "seat": "سيات", "opel": "اوبل|أوبل", "renault": "رينو", "peugeot": "بيجو", "citroen": "سيتروين|ستروين", "fiat": "فيات|فيت ",
         "chery": "شيري|شيرى", "speranza": "سبرانزا|اسبرانزا", "geely": "جيلي", "byd": "بي واي دي", "honda": "هوندا", "mazda": "مازدا",
         "mitsubishi": "ميتسوبيشي|متسوبيشي", "suzuki": "سوزوكي", "subaru": "سوبارو", "jeep": "جيب", "ford": "فورد", "lada": "لادا",
         "daewoo": "دايو", "lanos": "لانوس", "volvo": "فولفو", "lexus": "لكزس", "porsche": "بورش", "tesla": "تسلا", "mg": "ام جي|إم جي",
         "jetour": "جيتور", "haval": "هافال", "jac": "جاك", "proton": "بروتون", "land": "لاند", "infiniti": "انفينيتي", "dodge": "دودج"}
# the models seen here: another word after the maker ("jeep mirror cute") is about the product, not the car
_MODELS = set("""verna matrix elantra accent tucson creta tipo punto astra corsa vectra insignia tiggo arrizo speranza envy lanos nubira aveo cruze optra
corolla yaris camry fortuner hilux city civic accord sunny sentra qashqai juke tiida logan duster megane clio kadjar golf polo passat jetta tiguan
octavia superb fabia cerato sportage rio picanto sorento carens lancer outlander pajero swift ertiga dzire liberty cherokee wrangler renegade focus
fiesta axela berlingo picasso elysee rover discovery sprinter vito""".split())
_OTHER_CARS = re.compile("لوجان|داستر|جولف|باسات|اوكتافيا|أوكتافيا|كورولا|لانسر|النترا|إلنترا|اكسنت|أكسنت|تيجو|سيراتو|سبورتاج")
_VR = "نظارة الواقع الافتراضي"
_DEVICES = [
    (r"(?:meta |oculus )?quest(?: ?[23]s?)?(?: pro)?|oculus(?: (?:quest|rift|go))?(?: ?[23]s?)?|psvr ?2?|ps ?vr ?2?", _VR, "النظارة", "كويست|اوكيولوس|أوكولوس|اوكولوس"),
    (r"(?:sony )?(?:playstation|ps) ?[345](?: (?:slim|pro))?", "بلايستيشن", "الجهاز", "بلاي ?ستيشن|بلايستايشن"),
    (r"xbox(?: (?:one|series|360))?(?: [sx])?", "إكس بوكس", "الجهاز", "اكس ?بوكس|إكس ?بوكس"),
    (r"nintendo(?: switch)?(?: (?:oled|lite|2))?", "نينتندو", "الجهاز", "نينتندو|ننتندو"),
    (r"steam deck", "جهاز ألعاب", "الجهاز", "ستيم"),
    (r"(?:apple )?iphone ?(?:\d{1,2}|x[sr]?|se)?(?: ?(?:pro max|pro|plus|mini|max|air))?", "موبايل", "الموبايل", "ايفون|آيفون|أيفون"),
    (r"(?:samsung )?galaxy (?:[asmfz]|note|tab|watch|buds|fold|flip) ?\w{0,4}(?: (?:ultra|plus|fe|pro|lite))?", "", "الجهاز", "جالكسي|جالاكسي|جلاكسي|سامسونج"),
    (r"(?:xiaomi )?(?:redmi|poco)(?: note)? ?\w{1,4}(?: (?:pro|plus|ultra))*", "موبايل", "الموبايل", "ريدمي|ريدمى|بوكو|شاومي"),
    (r"(?:apple )?airpods(?: (?:pro|max))?(?: ?[1234])?", "سماعة", "السماعة", "ايربودز|إيربودز|اير بودز"),
    (r"apple watch(?: (?:series|ultra|se))?(?: ?\d{1,2})?", "ساعة", "الساعة", "ساعة ابل|ساعة أبل|ابل ووتش"),
    (r"(?:apple )?macbook(?: (?:pro|air))?", "لابتوب", "اللابتوب", "ماك ?بوك"),
    (r"(?:apple )?ipad(?: (?:pro|air|mini))?", "تابلت", "التابلت", "ايباد|آيباد|أيباد"),
    (r"gopro(?: hero)?(?: ?\d{1,2})?", "كاميرا", "الكاميرا", "جو ?برو"),
]
_DEVICE_RX = [(re.compile(rf"(?:the )?({rx})(?![a-z0-9])"), kind, itself, re.compile(ar)) for rx, kind, itself, ar in _DEVICES]
_FOR = re.compile(r"(?<![a-z0-9])(?:for|fits?|compatible with|suitable for)(?: the)? ")
_CASED = {"bmw", "vw", "mg", "byd", "jac", "gt", "gti", "gle", "glc", "rs", "ps", "dji", "suv", "tt", "ix", "xl"}


def _words_of(url: str) -> str:
    """The English words in a Jumia product link; a long one is cut mid-word, so its last word goes."""
    u = urlsplit(url or "")
    if "jumia.com" not in u.netloc:
        return ""
    slug = u.path.rsplit("/", 1)[-1].lower()
    slug = re.sub(r"(?:-\d{6,})?\.html$", "", slug)
    if len(slug) >= 118 and "-" in slug:
        slug = slug.rsplit("-", 1)[0]
    return slug.replace("-", " ")


def _show(words: list[str]) -> str:
    return " ".join(w.upper() if w in _CASED or re.fullmatch(r"[a-z]{0,2}\d+[a-z]{0,2}|[a-z]{1,2}", w) else w.capitalize() for w in words)


_ANY = re.compile(r"(?:apple |xiaomi |samsung )?(?:iphone|ipad|macbook|airpods|galaxy \w|apple watch)", re.I)
_LATIN_DEVICE = re.compile(r"huawei|honor|xiaomi|redmi|oppo|realme|amazfit|iphone|galaxy", re.I)
_BIKE = re.compile("موتوسيك|متوسيك|دراج|اسكوتر|سكوتر")
_CAR = re.compile("سيار|عربي|مركب")
_NICE = [(r"\bIphone", "iPhone"), (r"\bIpad", "iPad"), (r"\bAirpods", "AirPods"), (r"\bMacbook", "MacBook"), (r"\bPlaystation", "PlayStation"),
         (r"\bGopro", "GoPro"), (r"\bPsvr", "PSVR"), (r"\bSE\b", "SE"), (r"\bSperanza\b", "Speranza")]


@lru_cache(maxsize=20000)
def goes_with(title: str | None, url: str | None, category: str | None = None) -> str | None:
    """"مناسب لعربية Chery Speranza 516", "إكسسوار لنظارة الواقع الافتراضي Oculus Quest (مش النظارة نفسها)", or None."""
    if category == "mobiles" or not title:
        return None
    text, low = _words_of(url or ""), title.lower()
    for m in _FOR.finditer(text):
        rest = text[m.end():]
        for rx, kind, itself, arabic in _DEVICE_RX:
            if d := rx.match(rest):
                name = " ".join(d.group(1).split())
                if arabic.search(title) or any(w in low for w in name.split() if len(w) >= 4) or name in low:
                    return None                        # the name says so already
                if _ANY.fullmatch(name) or _LATIN_DEVICE.search(title):
                    return None                        # for everything, or the name lists what it fits
                shown = _show(name.split())
                for a, b in _NICE:
                    shown = re.sub(a, b, shown)
                return f"إكسسوار ل{kind + ' ' if kind else 'ـ '}{shown} (مش {itself} {'نفسها' if itself.endswith('ة') else 'نفسه'})"
        first = rest.split(" ", 1)[0]
        if first in _CARS:
            words = [first]
            for w in rest.split()[1:4]:
                if not (w in _MODELS or w in _CARS or re.fullmatch(r"[a-z]{0,2}\d{1,3}[a-z]?", w)):
                    break
                words.append(w)
            if len(words) < 2 and first in ("seat", "land", "jeep", "ford", "dodge", "mg", "jac") or first == "land" and "rover" not in words:
                continue                               # "for seat": a chair, not the car maker
            if _OTHER_CARS.search(title) or any(re.search(ar, title) for ar in _CARS.values()):
                return None                            # the name says which car
            if any(re.search(rf"(?<![a-z]){c}(?![a-z])", low) for c in _CARS):
                return None
            if _BIKE.search(title) or len(words) < 2 and not _CAR.search(title):
                return None
            return f"مناسب لعربية {_show(words)}"
    return None


_NO_NAME = re.compile(r"^915 generation\s+(?=\S)", re.I)
_NO_NAME_AR = re.compile(r"\s*(?:[-–]\s*|من\s+)?(?:915 (?:جينيريشن|جنيريشن|جينيرشن|جيل)|(?:ال)?جيل 915|915 generation)(?=\s|$|[-–،,])", re.I)


def tidy(title: str) -> str:
    """A reseller's name written twice around the product ("915 Generation طقم ... من 915 جينيريشن") says nothing: out."""
    if not _NO_NAME.match(title or ""):
        return title
    t = _NO_NAME_AR.sub("", _NO_NAME.sub("", title)).strip(" -–،,")
    return t if len(t) >= 6 else title


def arabic_first(title: str) -> str:
    """An Arabic name that begins with an English word is laid out from the wrong side: say it reads right to left."""
    return "\u200f" + title if re.search(r"[\u0621-\u064a]{2}", title) and not re.match(r"[\u0600-\u06ff]", title) else title
