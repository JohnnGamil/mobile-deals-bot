"""Installments with no interest and no fees ("تقسيط بدون فوايد"): you pay exactly the price, split by month.

Where it comes from:
  Orange     each product in the shop's catalog list has monthly x months: it counts when that is the price
  Mobilaty   each product in the listing names its payment plans ("تقسيط بنك مصر (0% رسوم شراء، 0% فوائد) — 12 شهر")
  Vodafone   each version on a product page has its monthly amount: monthly x months = price means 0%
  2B         product pages carry every provider's plans (months, fees, interest, monthly): read from a few
             phone pages every 6 hours, a plan counts only if it has no fees and monthly x months = price
  Dream 2000 product pages show "6 شهر • 0% فوائد • 0% مصاريف • 0% مقدم"
A plan is never taken on the store's word alone where the numbers are given: the sums must add up.
"""
from __future__ import annotations

import json
import re

NAMES = {"valu": "فاليو", "souhoola": "سهولة", "forsa": "فرصة", "aman": "أمان", "halan": "حالًا", "mylo": "مايلو",
         "contact": "كونتكت", "premium": "بريميم", "sympl": "سيمبل", "nbe": "البنك الأهلي", "cib": "CIB",
         "misr": "بنك مصر", "banque misr": "بنك مصر", "qnb": "QNB", "nbd": "الإمارات دبي الوطني", "nbk": "بنك الكويت الوطني",
         "mashreq": "المشرق", "banque du caire": "بنك القاهرة", "adcb": "أبوظبي التجاري", "hsbc": "HSBC",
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
    return v in (None, "", "0%", "0", 0) or (isinstance(v, str) and re.fullmatch(r"0+(\.0+)?\s*%?", v.strip()) is not None)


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
                if (_pct_is_zero(plan.get("fees")) and _pct_is_zero(plan.get("interest"))
                        and _pct_is_zero(plan.get("deposit")) and adds_up(monthly, months, price)):
                    out.append((arabic_name(prov.get("name", "")), months))
    return out


_DREAM = re.compile(r'dd-inst__logo">\s*<img[^>]+src="[^"]*/([A-Za-z]+)[^"/]*"[^>]*>.*?dd-inst__sub">\s*(\d+)\s*شهر'
                    r'\s*&bull;\s*0%\s*فوائد\s*&bull;\s*0%\s*مصاريف', re.S)


def dream_plans(html: str) -> list[tuple[str, int]]:
    """Dream 2000 product page block: provider logo + 'N شهر • 0% فوائد • 0% مصاريف'."""
    return [(arabic_name(m.group(1)), int(m.group(2))) for m in _DREAM.finditer(html)]


_MOBILATY = re.compile(r"تقسيط\s+([^,(]+?)\s*\(0%\s*رسوم شراء،\s*0%\s*فوائد\)\s*—\s*(\d+)\s*شه")


def mobilaty_plan(text: str) -> tuple[str, int] | None:
    """The longest 'تقسيط <bank> (0% رسوم شراء، 0% فوائد) — N شهر' a Mobilaty product lists."""
    found = [(m.group(1).strip(), int(m.group(2))) for m in _MOBILATY.finditer(text or "")]
    return max(found, key=lambda x: x[1]) if found else None


def months_for(monthly: float, price: float) -> int | None:
    """Vodafone gives only the monthly amount: the plan is interest free when it divides the price exactly."""
    for n in sorted(STANDARD_MONTHS, reverse=True):
        if adds_up(monthly, n, price):
            return n
    return None


def best(plans) -> tuple[str, int] | None:
    """The longest plan; when several providers give it, their names together ("فرصة، CIB")."""
    plans = [p for p in plans or [] if p and p[1]]
    if not plans:
        return None
    months = max(p[1] for p in plans)
    names = list(dict.fromkeys(p[0] for p in plans if p[1] == months))
    return ("، ".join(names[:3]), months)


def encode(plan: tuple[str, int] | None) -> str | None:
    return f"{plan[0]}|{plan[1]}" if plan else None


def decode(value: str | None) -> tuple[str, int] | None:
    if not value or "|" not in value:
        return None
    name, _, months = value.rpartition("|")
    return (name, int(months)) if months.isdigit() else None


def line(plan: tuple[str, int], price: float, short: bool = False) -> str:
    name, months = plan
    monthly = price / months
    if short:
        return f"💳 {monthly:,.0f}×{months} بدون فوايد"
    return f"💳 تقسيط بدون فوايد ولا مصاريف: <b>{monthly:,.0f} ج.م</b> × {months} شهر ({name})"
