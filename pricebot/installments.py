"""Installments with no interest and no fees ("تقسيط بدون فوايد"): you pay exactly the price, split by month.

Where it comes from:
  Orange     each product in the shop's catalog list has monthly x months: it counts when that is the price
  Mobilaty   each product in the listing names its payment plans ("تقسيط بنك مصر (0% رسوم شراء، 0% فوائد) — 12 شهر")
  Vodafone   each version on a product page has its monthly amount: monthly x months = price means 0%
  2B         product pages carry every provider's plans (months, fees, interest, monthly), and they differ from
             phone to phone (CIB 18 months on one, no CIB on the next): each phone's page is read once a day, a plan
             counts only if it has no fees and monthly x months = price
  XPRS       product pages carry one table for the whole shop (months and fee percent)
  Dream 2000 product pages show "6 شهر • 0% فوائد • 0% مصاريف • 0% مقدم"
A plan is never taken on the store's word alone where the numbers are given: the sums must add up.
"""
from __future__ import annotations

import json
import re

NAMES = {"valu": "فاليو", "souhoola": "سهولة", "forsa": "فرصة", "aman": "أمان", "halan": "حالًا", "mylo": "مايلو",
         "contact": "كونتكت", "premium": "بريميم", "sympl": "سيمبل", "nbe": "البنك الأهلي", "cib": "CIB",
         "misr": "بنك مصر", "banque misr": "بنك مصر", "qnb": "QNB", "nbd": "الإمارات دبي الوطني", "nbk": "بنك الكويت الوطني",
         "mashreq": "المشرق", "banque du caire": "بنك القاهرة", "adib bank": "أبوظبي الإسلامي", "adib": "أبوظبي الإسلامي",
         "seven": "Seven", "klivvr": "كليفر", "adcb": "أبوظبي التجاري", "hsbc": "HSBC",
         "fab": "أبوظبي الأول", "aaib": "العربي الأفريقي", "saib": "SAIB", "tru": "ترو", "blnk": "بلينك"}
STANDARD_MONTHS = (3, 4, 6, 9, 10, 12, 15, 18, 24, 30, 36)


def arabic_name(name: str) -> str:
    n = (name or "").strip()
    return NAMES.get(n.lower(), n)


def adds_up(monthly: float, months: int, price: float) -> bool:
    """monthly x months is the price, give or take the rounding of the monthly amount (under 1 EGP a month):
    no percentage slack, so even a small hidden fee shows."""
    return months > 0 and abs(monthly * months - price) < months * 1.0


def _pct_is_zero(v) -> bool:
    return v in (None, "", "0%", "0", 0) or (isinstance(v, str) and re.fullmatch(r"0+(\.0+)?\s*%?\s*(فوائد|فائدة|مصاريف|مقدم|interest)?", v.strip()) is not None)


def twob_plans(html: str, price: float) -> list[tuple[str, int]]:
    """2B product page: the plans that cost nothing extra on this price."""
    m = re.search(r"<script[^>]*data-bnpl-data[^>]*>(.*?)</script>", html, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return []
    out = []
    for group in data.values() if isinstance(data, dict) else []:
        for prov in group if isinstance(group, list) else []:
            for plan in prov.get("plans") or []:
                try:
                    months, monthly = int(plan.get("months")), float(plan.get("monthly"))
                except (TypeError, ValueError):
                    continue
                if (months > 1 and _pct_is_zero(plan.get("fees")) and _pct_is_zero(plan.get("interest"))
                        and _pct_is_zero(plan.get("deposit")) and adds_up(monthly, months, price)):
                    out.append((arabic_name(prov.get("name", "")), months))
    return out


_XPRS_CALL = re.compile(r"plan\(\s*'([^']+)'\s*,\s*[\w.]+\s*,\s*(\d+)\s*,\s*([\d.]+)\s*(,[^)]*)?\)")
_XPRS_OBJ = re.compile(r"\{\s*name:[^{}]*\}")


def xprs_plans(html: str, now: float) -> list[tuple[str, int]]:
    """XPRS product page: the shop's own table. Kept: no fee, no interest, buyable online, not past its last day."""
    m = re.search(r"var rawData\s*=\s*\{(.*?)\n?\s*\};", html, re.S)
    if not m:
        return []
    out = [(arabic_name(n), int(mo)) for n, mo, fee, until in _XPRS_CALL.findall(m.group(1)) if float(fee) == 0 and not until]
    for o in _XPRS_OBJ.findall(m.group(1)):
        f = {k: v.strip() for k, v in re.findall(r"(\w+):\s*'?([^',}]+)", o)}
        if (f.get("m", "").isdigit() and f.get("admin") == "0" and f.get("down", "0") == "0"
                and not {"storeOnly", "until", "onInterest"} & set(f) and float(f.get("exp", "inf")) / 1000 > now):
            out.append((arabic_name(f["name"]), int(f["m"])))
    return out


_DREAM = re.compile(r'dd-inst__logo">\s*<img[^>]+src="[^"]*/([A-Za-z]+)[^"/]*"[^>]*>.*?dd-inst__sub">\s*(\d+)\s*شهر'
                    r'\s*&bull;\s*0%\s*فوائد\s*&bull;\s*0%\s*مصاريف', re.S)


def dream_plans(html: str) -> list[tuple[str, int]]:
    """Dream 2000 product page block: provider logo + 'N شهر • 0% فوائد • 0% مصاريف'."""
    return [(arabic_name(m.group(1)), int(m.group(2))) for m in _DREAM.finditer(html)]


_MOBILATY = re.compile(r"تقسيط\s+([^,(]+?)\s*\(0%\s*رسوم شراء،\s*0%\s*فوائد\)\s*—\s*(\d+)\s*شه")


def mobilaty_plan(text: str) -> tuple | None:
    """The 'تقسيط <bank> (0% رسوم شراء، 0% فوائد) — N شهر' plans a Mobilaty product lists: the longest, with every length."""
    found = [(m.group(1).strip(), int(m.group(2))) for m in _MOBILATY.finditer(text or "")]
    return best(found)


def months_for(monthly: float, price: float) -> int | None:
    """Vodafone gives only the monthly amount: the plan is interest free when it divides the price exactly."""
    for n in sorted(STANDARD_MONTHS, reverse=True):
        if adds_up(monthly, n, price):
            return n
    return None


def best(plans) -> tuple | None:
    """(providers of the longest plan, its months, every interest-free length, each provider's own longest),
    e.g. ("الإمارات دبي الوطني", 24, (6, 12, 18, 24), (("الإمارات دبي الوطني", 24), ("CIB", 18), ("بنك مصر", 18)))."""
    plans = [p for p in plans or [] if p and p[1]]
    if not plans:
        return None
    months = max(p[1] for p in plans)
    names = list(dict.fromkeys(p[0] for p in plans if p[1] == months))
    options = sorted({int(m) for p in plans for m in (p[2] if len(p) > 2 and p[2] else (p[1],))})
    longest: dict[str, int] = {}
    for p in plans:
        for name in str(p[0]).split("، "):
            longest[name] = max(longest.get(name, 0), int(p[1]))
    per = tuple(sorted(longest.items(), key=lambda x: (-x[1], x[0])))
    return ("، ".join(names[:3]), months, tuple(options), per if len(per) > 1 else ())


def options_of(plan) -> tuple:
    return tuple(plan[2]) if plan and len(plan) > 2 and plan[2] else ((plan[1],) if plan else ())


def providers_of(plan) -> tuple:
    return tuple(plan[3]) if plan and len(plan) > 3 and plan[3] else ()


def encode(plan) -> str | None:
    """'name|months', plus '|6,12,18' when there are other lengths and '|CIB:18;بنك مصر:18' per provider."""
    if not plan:
        return None
    opts, per = options_of(plan), providers_of(plan)
    out = f"{plan[0]}|{plan[1]}"
    if len(opts) > 1 or per:
        out += "|" + ",".join(map(str, opts))
    if per:
        out += "|" + ";".join(f"{n}:{m}" for n, m in per)
    return out


def decode(value: str | None) -> tuple | None:
    """'بنك مصر|12' or 'بنك مصر|12|3,6,9,12' or '...|CIB:18;بنك مصر:18' -> (name, months, lengths, providers)."""
    if not value or "|" not in value:
        return None
    parts = value.split("|")
    name, rest = parts[0], parts[1:]
    if not rest or not rest[0].isdigit():
        return None
    months = int(rest[0])
    opts = tuple(int(x) for x in rest[1].split(",") if x.isdigit()) if len(rest) > 1 and rest[1] else (months,)
    per = []
    if len(rest) > 2 and rest[2]:
        for item in rest[2].split(";"):
            n, _, m = item.rpartition(":")
            if n and m.isdigit():
                per.append((n, int(m)))
    return (name, months, opts or (months,), tuple(per))


def _months_word(n: int) -> str:
    return f"{n} شهور" if 3 <= n <= 10 else f"{n} شهر"


COMMON = (3, 6, 9, 12, 18, 24, 30, 36)


BANKS = ("CIB", "بنك مصر", "البنك الأهلي", "الإمارات دبي الوطني", "QNB", "أبوظبي التجاري", "أبوظبي الإسلامي",
         "بنك الكويت الوطني", "بنك قناة السويس")


def bank_months(plan, bank: str | None) -> int | None:
    """The longest 0% length the user's own bank card gets on this plan, when we know it."""
    if not plan or not bank:
        return None
    per = dict(providers_of(plan))
    if bank in per:
        return per[bank]
    if bank in str(plan[0]).split("، "):
        return int(plan[1])
    return None


def line(plan, price: float, short: bool = False, where: str | None = None, bank: str | None = None) -> str:
    """Short: '💳 لحد 24 شهر بدون فوايد (2,125/شهر)'.
    Full: the longest plan first, then the monthly amount of every other length on offer."""
    name, months = plan[0], plan[1]
    opts = options_of(plan)
    mine = bank_months(plan, bank)
    per = providers_of(plan)
    if short:
        if mine:
            return f"💳 بكارتك {bank} لحد {_months_word(mine)} بدون فوايد ({price / mine:,.0f}/شهر)"
        names = str(name).split("، ")
        if bank and not per and all(n in BANKS for n in names):
            return f"💳 لحد {_months_word(months)} بدون فوايد بكارت {name} بس، مش {bank}"
        if bank and per:
            return f"💳 لحد {_months_word(months)} بدون فوايد بس مش بكارت {bank}"
        return f"💳 لحد {_months_word(months)} بدون فوايد ({price / months:,.0f}/شهر)"
    place = f" في {where}" if where else ""
    text = (f"💳 تقسيط بدون فوايد ولا مصاريف لحد <b>{_months_word(months)}</b>{place} ({name}): "
            f"<b>{price / months:,.0f} ج.م</b> في الشهر")
    others = [m for m in opts if m != months and m in COMMON][-4:]
    if per:
        text += "\n    لحد كام شهر حسب البنك أو الشركة: " + " · ".join(f"{n} {m}" for n, m in per[:5])
    if mine:
        text += f"\n    🏦 بكارتك {bank}: لحد <b>{_months_word(mine)}</b> = <b>{price / mine:,.0f} ج.م</b> في الشهر"
    elif bank and per:
        text += f"\n    🏦 {bank} مش من البنوك اللي عليها العرض ده"
    if others:
        text += "\n    المدد المتاحة: " + " · ".join(f"{_months_word(m)} = {price / m:,.0f}" for m in others + [months])
    return text
