"""One short Arabic line under an English store title, so anyone can tell what it is at a glance:
"Fresh 13 KG Automatic Washing Machine 500018892" -> "غسالة فريش · 13 كيلو · أوتوماتيك".

What the thing is, its maker in Arabic letters, then the few numbers people buy it by (size, kilos, litres,
processor, memory). Words the line can't read are left out, never guessed.
"""
from __future__ import annotations

import re

MAKERS = {
    "lenovo": "لينوفو", "dell": "ديل", "hp": "اتش بي", "asus": "أسوس", "acer": "أيسر", "msi": "إم إس آي", "apple": "أبل",
    "macbook": "أبل", "ipad": "أبل", "airpods": "أبل", "microsoft": "مايكروسوفت", "huawei": "هواوي", "honor": "هونر",
    "samsung": "سامسونج", "galaxy": "سامسونج", "xiaomi": "شاومي", "redmi": "شاومي", "lg": "إل جي", "sony": "سوني",
    "toshiba": "توشيبا", "sharp": "شارب", "fresh": "فريش", "beko": "بيكو", "bosch": "بوش", "zanussi": "زانوسي",
    "tornado": "تورنيدو", "unionaire": "يونيون إير", "midea": "ميديا", "haier": "هاير", "hisense": "هايسنس",
    "kiriazi": "كريازي", "ariston": "أريستون", "white": "وايت بوينت", "whirlpool": "ويرلبول", "kelvinator": "كلفينيتور",
    "jbl": "جي بي إل", "anker": "أنكر", "soundcore": "أنكر", "marshall": "مارشال", "oraimo": "أورايمو", "amazfit": "أمازفيت",
    "oppo": "أوبو", "infinix": "إنفينكس", "realme": "ريلمي", "tcl": "تي سي إل", "ata": "ATA", "philips": "فيليبس",
    "panasonic": "باناسونيك", "jac": "جاك", "koldair": "كولدير", "kospet": "كوسبيت", "lenovo's": "لينوفو",
    "logitech": "لوجيتك", "redragon": "ريدراجون", "haylou": "هايلو", "qcy": "QCY", "edifier": "إديفاير", "skullcandy": "سكل كاندي",
    "beats": "بيتس", "bose": "بوز", "garmin": "جارمن", "fitbit": "فيتبيت", "teclast": "تكلاست", "alcatel": "ألكاتيل",
}

# what the thing is, per kind of page: the first rule that matches wins
_TYPES = {
    "laptop": [(r"gaming", "لابتوب ألعاب"), (r"2[- ]?in[- ]?1|x360|flip|yoga", "لابتوب 2 في 1 (بيتقلب تابلت)"),
               (r"macbook", "لابتوب ماك بوك"), (r"", "لابتوب")],
    "tablet": [(r"kids", "تابلت أطفال"), (r"", "تابلت")],
    "tv": [(r"", "شاشة تلفزيون")],
    "fridge": [(r"deep freezer|chest freezer|ديب فريزر|freezer$", "ديب فريزر"), (r"mini ?bar|ميني بار", "ثلاجة ميني بار"),
               (r"side by side", "ثلاجة سايد باي سايد"), (r"", "ثلاجة")],
    "washer": [(r"dish ?washer|غسالة أطباق", "غسالة أطباق"), (r"dryer", "غسالة ونشافة"), (r"", "غسالة هدوم")],
    "audio": [(r"soundbar|sound bar|ساوند بار", "ساوند بار"), (r"speaker|سبيكر|مكبر", "سبيكر"),
              (r"earbuds|airpods|\bbuds\b|tws|true wireless", "سماعة إيربودز لاسلكية"),
              (r"head ?phones?|over[- ]ear|on[- ]ear|headset", "سماعة رأس"), (r"ear ?phones?|in[- ]ear", "سماعة أذن"),
              (r"", "سماعة")],
    "watch": [(r"\bband\b", "سوار ذكي"), (r"", "ساعة ذكية")],
}

_NUM = r"(?<![\d.])(\d{1,3}(?:[.,]\d{1,2})?)"
# (pattern, Arabic with {n} for the number) in the order they're read out
_SPECS = [
    (rf"{_NUM}\s*(?:-|\s)?(?:inch(?:es)?|in\b|\"|”|″|بوصة|بوصه)", "{n} بوصة"),
    (rf"{_NUM}\s*(?:kgs?|kilos?|كيلو|كجم)\b", "{n} كيلو"),
    (rf"(\d{{2,4}})\s*(?:l|lt|ltr|liters?|litres?|لتر)\b", "{n} لتر"),
    (rf"{_NUM}\s*(?:ft|feet|cu\.? ?ft|قدم)\b", "{n} قدم"),
    (r"\b(core ?ultra ?[579]|core ?i[3579]|ryzen ?[3579]|apple m[1-5](?: pro| max)?|\bm[1-5](?: pro| max)?(?= chip|\b)|celeron|snapdragon x\w*)",
     "{n}"),
    (r"(\d{1,2})\s*gb\s*(?:of\s*)?(?:ram|ddr\d?|lpddr\d?x?|memory|unified)", "رامات {n} جيجا"),
    (r"(\d{3,4})\s*gb\s*(?:ssd|nvme|pcie)|(\d)\s*tb\s*(?:ssd|nvme)", "SSD {n}"),
]
_FLAGS = {
    "tv": [(r"\b(?:8k)\b", "8K"), (r"\b(?:4k|uhd|ultra hd)\b", "4K"), (r"\b(?:full ?hd|fhd|1080p)\b", "فل HD"),
           (r"\boled\b", "OLED"), (r"\bqled\b", "QLED"), (r"\bsmart\b|google tv|android tv|webos|vidaa", "سمارت")],
    "washer": [(r"twin ?tub|حوضين", "حوضين"), (r"half[- ]?auto|semi[- ]?auto|نص", "نص أوتوماتيك"),
               (r"(?<!half )(?<!semi )\b(?:fully )?automatic\b|أوتوماتيك|اوتوماتيك", "فول أوتوماتيك"),
               (r"top[- ]?load", "تحميل من فوق"), (r"front[- ]?load", "تحميل من قدام"), (r"inverter|انفرتر", "إنفرتر"),
               (r"steam|بخار", "بخار")],
    "fridge": [(r"no[- ]?frost|نو ?فروست", "نو فروست"), (r"de[- ]?frost|ديفروست", "ديفروست"), (r"inverter", "إنفرتر"),
               (r"digital|ديجيتال|رقمي", "ديجيتال")],
    "audio": [(r"noise cancel+ing|\banc\b|عازل", "عازلة للصوت"), (r"wireless|bluetooth|لاسلكي|بلوتوث", "بلوتوث"),
              (r"gaming|جيمنج", "للألعاب")],
    "watch": [(r"call|مكالمات", "بتتكلم منها"), (r"\bgps\b", "GPS"), (r"amoled", "شاشة AMOLED")],
    "tablet": [(r"\b(?:5g|4g|lte|cellular|sim)\b", "بشريحة"), (r"(\d{2,4})\s*gb(?!\s*ram)", "{n} جيجا")],
    "laptop": [(r"touch ?screen|touch\b", "شاشة تاتش")],
}
_ARABIC = re.compile(r"[؀-ۿ]")


def _cpu(n: str) -> str:
    """"core i7" -> "Core i7", "apple m2 pro" -> "M2 Pro", "ryzen 5" -> "Ryzen 5"."""
    n = re.sub(r"^apple ", "", n.strip())
    n = re.sub(r"core ?ultra ?", "Core Ultra ", n)
    n = re.sub(r"core ?i", "Core i", n)
    n = re.sub(r"ryzen ?", "Ryzen ", n)
    n = re.sub(r"\bm(\d)", r"M\1", n).replace(" pro", " Pro").replace(" max", " Max")
    return n.replace("celeron", "Celeron").replace("snapdragon", "Snapdragon")


def describe(title: str, kind: str) -> str:
    """The Arabic line for an English title on a kind's page, or "" for a title that's already Arabic."""
    t = title or ""
    if len(_ARABIC.findall(t)) >= 4 or kind not in _TYPES:
        return ""
    low = t.lower()
    what = next(ar for rx, ar in _TYPES[kind] if re.search(rx, low))
    first = re.sub(r"[^a-z']", "", (low.split() or [""])[0])
    maker = MAKERS.get(first) or next((MAKERS[w] for w in re.findall(r"[a-z]+", low)[:3] if w in MAKERS), "")
    if maker and maker not in what and not (maker == "أبل" and "ماك بوك" in what):
        what += " " + maker
    parts = [what]
    for rx, ar in _SPECS:
        m = re.search(rx, low)
        if m:
            n = re.sub(r"^0+(?=\d)", "", next(g for g in m.groups() if g).replace(",", "."))
            if ar == "{n}":
                n = _cpu(n)
            line = ar.format(n=n.strip())
            if kind in ("watch", "audio") and "بوصة" in line:
                continue                                    # a watch's screen size isn't news
            if kind in ("tv", "laptop", "tablet", "watch") and "كيلو" in line:
                continue                                    # a laptop's weight isn't what it's bought by
            if kind in ("laptop", "tablet", "watch", "audio") and ("لتر" in line or "قدم" in line):
                continue
            if kind not in ("laptop", "tablet") and ("رامات" in line or "SSD" in line or ar == "{n}"):
                continue
            parts.append(line)
    for rx, ar in _FLAGS.get(kind, []):
        m = re.search(rx, low)
        if m and ar not in parts:
            if ar == "حوضين" or ar == "نص أوتوماتيك":
                parts = [p for p in parts if p != "فول أوتوماتيك"]
            if ar == "فول أوتوماتيك" and ("حوضين" in parts or "نص أوتوماتيك" in parts):
                continue
            if ar == "فل HD" and "4K" in parts:
                continue
            parts.append(ar.format(n=m.group(1)) if "{n}" in ar else ar)
    return " · ".join(parts[:5])
