"""Arabic message text for deal alerts and price history."""
from __future__ import annotations

import html
import re
import time

from .links import shop
from . import installments
from .catalog import short_title
from .words import count
from .arname import arabic_line, exact_name


def _cat(r):
    try:
        return r["category"]
    except (KeyError, IndexError, TypeError):
        return getattr(r, "category", None)


def what_is(title, category=None, sep: str = "\n") -> str:
    """Under an English product name: what it is, in Arabic ('↳ كيبورد'). Empty for Arabic names and phones."""
    ar = arabic_line(title, category)
    return f"{sep}↳ <i>{html.escape(ar)}</i>" if ar else ""
from .deals import DAY, DealInfo
from .stores import STORE_LABELS, Product

SPARKS = "▁▂▃▄▅▆▇█"


def egp(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v:,.0f} ج.م" if v >= 100 else f"{v:,.2f} ج.م"


def sparkline(prices: list[float]) -> str:
    if len(prices) < 2:
        return ""
    lo, hi = min(prices), max(prices)
    if hi == lo:
        return SPARKS[3] * min(len(prices), 24)
    step = max(1, len(prices) // 24)
    pts = prices[::step][-24:]
    return "".join(SPARKS[int((x - lo) / (hi - lo) * (len(SPARKS) - 1))] for x in pts)


TAX_LABELS = {"paid": "✅ مدفوعة (مكتوبة في الإعلان)", "unpaid": "❌ مش مدفوعة / نسخة دولية"}


def tax_line(tax: str | None) -> str:
    return "🧾 الضريبة: " + TAX_LABELS.get(tax or "", "❓ مش مكتوبة في الإعلان، اسأل البايع قبل ما تشتري")


def what(p: Product) -> str:
    return "الموبايل" if p.category == "mobiles" else "المنتج"


def compare_lines(p: Product, d: DealInfo) -> list[str]:
    if not d.others:
        return [f"🔎 مش لاقيين نفس {what(p)} في متجر تاني نقارن بيه"]
    others = " · ".join(f"{STORE_LABELS.get(s, s)} {egp(pr)}" for s, pr, _ in sorted(d.others, key=lambda o: o[1]))
    out = [f"🔎 نفس {what(p)} في متاجر تانية: {others}"]
    if d.vs_others is not None and d.vs_others >= 3:
        out.append(f"✅ أرخص من أقل سعر في باقي المتاجر بـ {d.vs_others:.0f}%")
    elif d.vs_others is not None and d.vs_others <= -3:
        out.append(f"⚠️ أغلى من متجر تاني بـ {-d.vs_others:.0f}%")
    if d.claimed_discount >= 15 and d.claim_verified is False:
        out.append(f"⚠️ خصم الـ {d.claimed_discount:.0f}% اللي المتجر كاتبه مش حقيقي: {what(p)} بيتباع بنفس السعر تقريباً في مكان تاني")
    return out


def deal_text(p: Product, d: DealInfo, reason: str = "", verdict: str | None = None) -> str:
    """Short and plain: what it costs, why it's a deal (one or two lines), where else, and only the warnings
    that matter. The tax line is for phones only (it decides whether a phone works on the network)."""
    title = html.escape(short_title(p.title, 95))      # the name, not a paragraph of specs
    store = STORE_LABELS.get(p.store, p.store) + (f" · {html.escape(p.seller)}" if p.seller else "")
    lines = [f'{d.fire} <a href="{html.escape(shop(p))}"><b>{title}</b></a>' + what_is(p.title, p.category), ""]
    if reason:
        lines.append(reason)
    lines.append(f"💰 <b>{egp(p.price)}</b> في {store}")
    why = []
    if d.is_all_time_low:
        why.append("🏆 أقل سعر شفناه ليه")
    if d.prev and d.drop_vs_prev >= 1:
        why.append(f"↘️ كان {egp(d.prev)} (نزل {d.drop_vs_prev:.0f}%)")
    elif d.avg30 and d.drop_vs_avg >= 1:
        why.append(f"📉 أقل من سعره العادي بـ {d.drop_vs_avg:.0f}% (عادةً {egp(d.avg30)})")
    if why:
        lines.append(" · ".join(why))
    if verdict:
        lines.append(verdict)
    if p.coupon:
        after = f" ← بعده: <b>{egp(p.coupon_price)}</b>" if p.coupon_price else ""
        text, _, code = p.coupon.partition(" — الكود: ")
        code_txt = f" — الكود: <code>{html.escape(code)}</code>" if code else ""
        lines.append(f"🎟️ {html.escape(text)}{code_txt}{after}")
        if not p.coupon_price:
            lines.append("   الكوبون ده ليه حد أقصى مش مكتوب (غالبًا 25-50 ج.م): جربه في السلة الأول")
    if d.others:                       # one line: the next cheapest store, and what you save in pounds
        s0, p0, _ = min(d.others, key=lambda o: o[1])
        name0 = STORE_LABELS.get(s0, s0)
        if p0 >= p.price * 1.03:
            if "أرخص من باقي المتاجر" in (reason or ""):
                lines.append(f"🔎 أقرب سعر ليه: {name0} بـ {egp(p0)}، يعني هتوفر <b>{egp(p0 - p.price)}</b>")
            else:
                lines.append(f"✅ أرخص من {name0} ({egp(p0)}) بـ <b>{egp(p0 - p.price)}</b>")
        elif p0 <= p.price * 0.97:
            lines.append(f"⚠️ {name0} بيبيعه أرخص: <b>{egp(p0)}</b>")
        else:
            lines.append(f"🟰 نفس السعر تقريبًا في {name0} ({egp(p0)})")
    if d.fake_discount and p.list_price:
        lines.append(f"🎭 خصم وهمي: عمرنا ما شفناه بـ {egp(p.list_price)}")
    elif d.claimed_discount >= 15 and d.claim_verified is False:
        lines.append(f"⚠️ خصم الـ {d.claimed_discount:.0f}% مش حقيقي: بيتباع بنفس السعر تقريبًا في مكان تاني")
    if p.category == "mobiles":
        lines.append({"paid": "🧾 الضريبة مدفوعة", "unpaid": "🧾 الضريبة مش مدفوعة: هتدفعها عشان يشتغل على الشبكة"}
                     .get(d.tax or "", "🧾 الضريبة مش مكتوبة: اسأل قبل ما تشتري"))
    return "\n".join(lines)


def hot_text(p: Product, d: DealInfo, reason: str) -> str:
    """The loud one, for the few deals that are really big: what, how much off, what it was, and the proof."""
    head, _, off = reason.partition(": ")
    fell = "خصم" in off
    was = d.fell_from if fell else d.cheapest_other[1]
    near = d.cheapest_other
    lines = [f"🔥🔥 <b>{head.lstrip('🔥 ')}</b> 🔥🔥", "",
             f'<a href="{html.escape(shop(p))}"><b>{html.escape(short_title(p.title, 95))}</b></a>' + what_is(p.title, p.category), "",
             f"💥 {off}، يعني هتوفر <b>{egp(was - p.price)}</b>",
             f"💰 <b>{egp(p.price)}</b> في {STORE_LABELS.get(p.store, p.store)}" + (f" بدل <s>{egp(was)}</s>" if fell else "")]
    if fell:
        lines.append("✅ أقل سعر سجلناه ليه الفترة اللي فاتت"
                     + (f"، وأقرب متجر ({STORE_LABELS.get(near[0], near[0])}) بـ {egp(near[1])}" if near and near[1] > p.price * 1.01 else ""))
    else:
        lines.append(f"✅ قارناه بـ {stores_word(len({o[0] for o in d.others}))}، وأقربهم {STORE_LABELS.get(near[0], near[0])} بـ {egp(near[1])}")
    if p.category == "mobiles":
        lines.append("🧾 الضريبة مدفوعة" if d.tax == "paid" else "🧾 الضريبة مش مكتوبة: اسأل قبل ما تشتري")
    lines.append("⏳ السعر ممكن يتغير في أي وقت")
    return "\n".join(lines)


def history_text(title: str, rows, now: int | None = None) -> str:
    now = now or int(time.time())
    prices = [r["price"] for r in rows]
    if not prices:
        return "لسه مفيش تاريخ أسعار للمنتج ده."
    days = max(1, round((now - rows[0]["ts"]) / DAY))
    return "\n".join([
        f"📈 <b>تاريخ السعر</b> — {html.escape(title[:120])}" + what_is(title),
        "",
        f"<code>{sparkline(prices)}</code>",
        f"أقل سعر: {egp(min(prices))}",
        f"أعلى سعر: {egp(max(prices))}",
        f"المتوسط: {egp(sum(prices) / len(prices))}",
        f"دلوقتي: {egp(prices[-1])}",
        f"({len(prices)} قراءة على مدار {count(days, 'd')})",
    ])


STORE_HOME = {"amazon": "https://www.amazon.eg", "noon": "https://www.noon.com/egypt-ar/",
              "jumia": "https://www.jumia.com.eg", "btech": "https://btech.com/ar", "dream2000": "https://dream2000.com",
              "vodafone": "https://eshop.vodafone.com.eg/ar/",
              "alsheikh": "https://alsheikhstores.com", "mobilaty": "https://mobilaty.com/ar/",
              "twob": "https://2b.com.eg/ar/", "orange": "https://eshop.orange.eg/ar/",
              "raya": "https://www.rayashop.com/ar", "tradeline": "https://tradelinestores.com",
              "kimo": "https://www.kimostore.net", "xprs": "https://myxprs.com"}


_CAP = re.compile(r"(?:max(?:imum)?\s+discount\s+(?:of\s+)?(?:EGP|LE)?\s*|(?:حتى|بحد أقصى|حد أقصى)\s*)([\d,]+)\s*(?:جنيه|ج\.?م|EGP|LE)?", re.I)


def code_cap(details: str) -> float | None:
    """Biggest saving a code allows, when the description says it ('حتى 50 جنيه', 'Max discount EGP 750')."""
    m = _CAP.search(details or "")
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    return v if v >= 5 else None   # 'حتى 10%' style matches are percents, not money


def _code_rank(c) -> tuple:
    cap = code_cap(c["details"])
    return (cap is None, -(cap or 0))


# what a code really took off when tried in a real cart (Dec 2026)
TRIED = {"OM30": "🧪 اتجرب على موبايل بـ 9,199: شال 25 ج.م بس 👎"}

_PCT = re.compile(r"(\d{1,2})\s*%|(\d{1,2})\s*(?:percent|بالمية|في المية)", re.I)
_MIN = re.compile(r"(?:orders?\s+(?:over|above|of|more than)|min(?:imum)?\s+(?:order|spend)(?:\s+of)?|"
                  r"تتجاوز|اللي فوق|فوق|أكثر من|اكثر من|بحد أدنى|حد أدنى)\s*(?:EGP|LE)?\s*([\d,]{3,})", re.I)
_BANKS = [("aaib|arab african", "البنك العربي الأفريقي"), ("nbe|national bank|الأهلي|الاهلي", "البنك الأهلي"),
          ("cib|commercial international|التجاري الدولي", "CIB"), ("banque misr|bm card|بنك مصر", "بنك مصر"),
          ("qnb", "QNB"), ("hsbc", "HSBC"), ("adib|abu dhabi islamic", "مصرف أبوظبي الإسلامي"),
          ("valu|فاليو", "ValU"), ("emirates nbd|enbd", "الإمارات دبي الوطني"), ("banque du caire|بنك القاهرة", "بنك القاهرة")]
_NEW = re.compile(r"new (?:users?|customers?)|first order|أول طلب|العملاء الجدد|للعملاء الجداد|welcome", re.I)
_GROCERY = re.compile(r"supermarket|grocery|سوبر ?ماركت|بقالة", re.I)


def code_line(code: str, details: str) -> str:
    """One plain line instead of the coupon site's ad copy: how much off, up to what, and the catch."""
    d = f"{code} {details or ''}"
    parts = []
    m = _PCT.search(details or "")
    pct = int(m.group(1) or m.group(2)) if m else None
    cap = code_cap(details)
    if pct and cap:
        parts.append(f"خصم {pct}% لحد <b>{int(cap):,} ج.م</b>")
    elif pct:
        parts.append(f"خصم {pct}%")
    elif cap:
        parts.append(f"خصم لحد <b>{int(cap):,} ج.م</b>")
    m = _MIN.search(details or "")
    if m and (v := int(m.group(1).replace(",", ""))) >= 100:
        parts.append(f"للطلبات فوق {v:,} ج.م")
    banks = {ar for rx, ar in _BANKS if re.search(rf"(?<![a-z])(?:{rx})(?![a-z])", d, re.I)}
    if banks:
        parts.append("بكارت " + " أو ".join(sorted(banks)) + " بس")
    if _NEW.search(d):
        parts.append("للعملاء الجداد")
    if _GROCERY.search(details or ""):
        parts.append("على السوبر ماركت")
    if code in TRIED:
        parts.append(TRIED[code])
    elif not cap:
        parts.append("الحد الأقصى مش مكتوب، جربه في السلة")
    return " · ".join(parts)


def _code_rank(c) -> tuple:
    cap = code_cap(c["details"])
    return (c["code"] in TRIED, cap is None, -(cap or 0))


def codes_text(codes, title: str = "🎟️ <b>أكواد الخصم الشغالة دلوقتي</b>") -> str:
    lines = [title, "(دوس على الكود تنسخه · الأكبر توفير الأول)"]
    by_store: dict[str, list] = {}
    for c in sorted(codes, key=_code_rank):
        by_store.setdefault(c["store"], []).append(c)
    for st, cs in by_store.items():
        home = shop(STORE_HOME.get(st, ""))
        name = STORE_LABELS.get(st, st)
        lines += ["", f'🏪 <b><a href="{html.escape(home)}">{name}</a></b>' if home else f"🏪 <b>{name}</b>"]
        for c in cs:
            lines.append(f"• <code>{html.escape(c['code'])}</code> — {code_line(c['code'], c['details'])}")
    lines.append("\n⚠️ من مواقع كوبونات، فاتأكد من الخصم في صفحة الدفع قبل ما تدفع.")
    return "\n".join(lines)


def coupon_digest_text(store_label: str, coupon: str, phones, favorites=(), everywhere: int = 0, start: int = 0) -> str:
    """A coupon and the phones it works on, 10 at a time from `start`. everywhere=N: the code was on N of the
    store's products (most of what it sells), so it is a code for the whole store and the phones are examples."""
    fav = [p for p in phones if (p.brand or "") in favorites]
    text, _, code = coupon.partition(" — الكود: ")
    code_txt = f"\n🔑 الكود: <code>{html.escape(code)}</code> (دوس عليه تنسخه)" if code else ""
    if start:
        lines = [f"🎟️ <b>{html.escape(text)}</b> — {store_label}: الموبايلات من {start + 1} لـ {min(start + 10, len(phones))}"
                 f" من {len(phones)}{code_txt}", ""]
    elif everywhere:
        lines = [f"🎟️ <b>{html.escape(text)}</b> — {store_label}{code_txt}",
                 f"✅ كود عام: شغال على أي حاجة تقريبًا في {store_label} (لقيناه على {everywhere:,} منتج)، مش الموبايلات دي بس",
                 "", "📱 أرخص موبايلات بيه:"]
    else:
        lines = [f"🎟️ <b>{html.escape(text)}</b> — {store_label}{code_txt}",
                 f"شغال على {len(phones)} منتج" + (f"، منهم {len(fav)} سامسونج ⭐" if fav else ""), ""]
    for n, p in enumerate(phones[start:start + 10], start + 1):
        after = f" ← <b>{egp(p.coupon_price)}</b> بعد الكوبون" if p.coupon_price else ""
        lines.append(f'{n}. <a href="{html.escape(shop(p))}">{html.escape(short_title(p.title, 60))}</a>\n    {egp(p.price)}{after}')
    return "\n".join(lines)


def _median(values: list[float]) -> float:
    v = sorted(values)
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def seen_ago(row, now: float | None = None) -> str:
    """' (🕒 من 5 ساعات)' when the bot last saw this price over 3 hours ago, else ''."""
    try:
        age = (now or time.time()) - (row["last_seen"] or 0)
    except (KeyError, IndexError, TypeError):
        return ""
    if age < 3 * 3600 or age > 30 * 86400:
        return ""
    from .words import ago
    return f" (🕒 السعر ده من {ago(age)})"


def stores_word(n: int) -> str:
    """Arabic counting: متجر واحد، متجرين، 3-10 متاجر، 11 وأكتر متجر."""
    return "متجر واحد" if n == 1 else "متجرين" if n == 2 else f"{n} متاجر" if n <= 10 else f"{n} متجر"


def ready(row) -> bool:
    """An offer to use as you buy it: not one whose tax is still to be paid, and not a used one."""
    from .verify import is_used
    return (row["tax"] or "") != "unpaid" and not is_used(row["title"] or "", _cat(row))


def _when(row) -> float:
    try:
        return row["last_seen"] or 0
    except (KeyError, IndexError, TypeError):
        return 0


def old_ones(rows: list) -> list:
    """The offers not seen for a day more than the newest one here: the price may be gone by now."""
    newest = max((_when(r) for r in rows), default=0)
    return [r for r in rows if newest - _when(r) > 86400]


def ready_first(rows: list) -> list:
    """The rows (cheapest first) with those that can really be bought now on top: see _ready_first; and a price nobody has
    seen for over a day doesn't lead while a store has a fresh one (the answer mentions it on a line of its own)."""
    rows = _ready_first(rows)
    if not rows:
        return rows
    late = {id(r) for r in old_ones(rows)}
    first = ready(rows[0])
    top = [r for r in rows if id(r) not in late and ready(r) == first]
    if not late or not top:
        return rows
    lead = {id(r) for r in top}
    return top + [r for r in rows if id(r) not in lead]


def _ready_first(rows: list) -> list:
    """One phone in several versions (rows are sorted cheapest first): the ones ready to use lead. "أرخص سعر 64,250" for
    an iPhone 17 Pro Max was one with its tax still to be paid (some 38% more), while the cheapest taxed one in the
    country, 88,900 at the same store, wasn't in the answer at all."""
    base = lambda r: "|".join((r["model_key"] or r["key"]).split("|")[:2])
    phones = all(_cat(r) == "mobiles" for r in rows[:40])     # several phones ("ايفون", "A17" in 4G and 5G): the same rule
    good = [r for r in rows if ready(r)] if phones or len({base(r) for r in rows[:8]}) == 1 else []
    if not good or not phones and len({base(r) for r in (rows[0], *good[:8])}) != 1:
        return rows
    return good + [r for r in rows if not ready(r)]


def odd_note(row) -> str:
    """'🧾 ضريبة مش مدفوعة' or '♻️ مجدد' on an offer that isn't ready(), else ''."""
    from .verify import is_used
    if is_used(row["title"] or "", _cat(row)):
        return "♻️ مستعمل" if re.search(r"\(\S* ?used\)|مستعمل", row["title"], re.I) else "♻️ مجدد"
    return "🧾 ضريبة مش مدفوعة" if row["tax"] == "unpaid" else ""


def price_text(query: str, rows, stats: dict, stats30: dict, limit: int = 6, verdict: str | None = None,
               plan_of=None, installments_only: bool = False, bank: str | None = None) -> str:
    """Answer to "how much is X", short and plain: the cheapest price, one line on whether it's a good time,
    one installment line, then one line per store (or per product when the search found different things)."""
    from . import installments
    from .verify import ram_gb
    plan_of = plan_of or (lambda r: None)
    stores = {}
    for r in rows:
        stores.setdefault(r["store"], r)          # rows are sorted cheapest first (see ready_first)
    base = lambda r: "|".join((r["model_key"] or r["key"]).split("|")[:2])
    one_model = len({base(r) for r in rows[:8]}) == 1
    best = rows[0]
    head = "💳 بالتقسيط بدون فوايد: " if installments_only else "🔎 "
    lines = [f"{head}<b>{html.escape(query)}</b> — في {stores_word(len(stores))}", ""]
    lines.append(f'💰 أرخص سعر: <b>{egp(best["last_price"])}</b> في {STORE_LABELS.get(best["store"], best["store"])}'
                 + (" (🧾 الضريبة مش مدفوعة)" if best["tax"] == "unpaid" else "") + seen_ago(best))
    lines.append(f'    <a href="{html.escape(shop(best))}">{html.escape(short_title(best["title"], 80))}</a>'
                 + what_is(best["title"], _cat(best), "\n    "))
    if ready(best):                                  # the same phone for less, but not the same thing
        for sign, words in (("🧾", "نسخة ضريبتها مش مدفوعة"), ("♻️", "مجدد أو مستعمل")):
            r = next((r for r in rows if odd_note(r).startswith(sign) and r["last_price"] < best["last_price"]), None)
            if one_model and r:
                lines.append(f'{sign} {words}: {egp(r["last_price"])} في <a href="{html.escape(shop(r))}">'
                             f'{STORE_LABELS.get(r["store"], r["store"])}</a>'
                             + (" (هتدفع الضريبة عشان يشتغل على الشبكة)" if sign == "🧾" else ""))
    late = [r for r in old_ones(rows) if r["last_price"] < best["last_price"] * 0.995 and ready(r) == ready(best)]
    if late:
        r = min(late, key=lambda r: r["last_price"])
        lines.append(f'🕒 {"كان" if one_model else "فيه أرخص"} بـ {egp(r["last_price"])} في <a href="{html.escape(shop(r))}">{STORE_LABELS.get(r["store"], r["store"])}</a>'
                     f'{seen_ago(r).replace("🕒 السعر ده ", "")}، اتأكد إنه لسه موجود')
    size_of = lambda r: int(((r["model_key"] or "").split("|") + ["0", "0", "0"])[2] or 0) if _cat(r) == "mobiles" else 0
    gb = lambda n: f"{n // 1024} تيرا" if n >= 1024 else f"{n} جيجا"
    by_size: dict[int, float] = {}                   # "S26": the 256 and the 512 are one phone at two prices
    if one_model:
        gone = {id(r) for r in old_ones(rows)}
        for r in rows[:300]:
            if size_of(r) and ready(r) == ready(best) and id(r) not in gone:
                by_size[size_of(r)] = min(r["last_price"], by_size.get(size_of(r), r["last_price"]))
        if len(by_size) > 1:
            lines.append("📦 أرخص سعر لكل مساحة: " + " · ".join(f"{gb(n)} <b>{egp(by_size[n])}</b>" for n in sorted(by_size)))
    if verdict:
        lines.append(verdict)
    elif one_model:                                  # averages of different products mean nothing
        low, avg = stats.get("all_time_low"), stats30.get("avg")
        if low and best["last_price"] <= low * 1.005:
            lines.append("🟢 ده أقل سعر شفناه ليه")
        elif avg and best["last_price"] > avg * 1.02:
            lines.append(f"🔴 أغلى من العادي بـ {(best['last_price'] / avg - 1) * 100:.0f}%: لو مش مستعجل استنى")
        elif low:
            lines.append(f"📉 أقل سعر شفناه: {egp(low)} (يوم {time.strftime('%d/%m', time.localtime(stats['low_ts']))})")
    planned = [(r, plan_of(r)) for r in rows[:300]]
    planned = [(r, p) for r, p in planned if p]
    if planned:
        months = lambda p: installments.bank_months(p, bank) or p[1]
        # the cheapest phone you can pay for without interest first: a longer plan on a dearer price
        # costs more in total, so it only gets a short "or" line after it
        r, p = min(planned, key=lambda x: (x[0]["last_price"], -months(x[1])))
        mine = " بكارتك" if bank and installments.bank_months(p, bank) else f" ({html.escape(p[0])})"
        lines.append(f'💳 أرخص تقسيط بدون فوايد: <b>{egp(r["last_price"])}</b> في '
                     f'<a href="{html.escape(shop(r))}">{STORE_LABELS.get(r["store"], r["store"])}</a> ← '
                     f'<b>{egp(r["last_price"] / months(p))}</b> في الشهر × {months(p)} شهر{mine}')
        r2, p2 = min(planned, key=lambda x: (x[0]["last_price"] / months(x[1]), x[0]["last_price"]))
        if r2["last_price"] / months(p2) < r["last_price"] / months(p) - 1:
            lines.append(f'    أو قسط أقل: {egp(r2["last_price"] / months(p2))} × {months(p2)} شهر في '
                         f'<a href="{html.escape(shop(r2))}">{STORE_LABELS.get(r2["store"], r2["store"])}</a>، '
                         f'بس الإجمالي أغلى بـ {egp(r2["last_price"] - r["last_price"])}')
    cheapest_by_model: dict[str, list] = {}          # [(price, store)] per model, tax-paid offers only
    for r in rows[:300]:
        if r["model_key"] and not re.search(r"\|0(\||$)", r["model_key"]) and (r["tax"] or "") != "unpaid":
            cheapest_by_model.setdefault(r["model_key"], []).append((r["last_price"], r["store"]))
    if one_model:
        gone = {id(r) for r in old_ones(rows)}
        shown = sorted(stores.values(), key=lambda r: (id(r) in gone, r["last_price"]))[:max(limit, 10)]   # every store, one line each
        rams = {r["store"]: ram_gb(r["title"] or "") for r in shown}
        mixed = len({x for x in rams.values() if x}) > 1
    else:
        shown, seen = [], set()
        for r in rows:                   # one line per product, not one per colour of it
            same = (r["store"], r["last_price"], r["model_key"] or r["title"][:45])
            if same not in seen:
                seen.add(same)
                shown.append(r)
            if len(shown) == limit:
                break
    lines += ["", "<b>أرخص المتاجر:</b>" if one_model else "<b>أرخص العروض:</b>"]
    for n, r in enumerate(shown, 1):
        label = STORE_LABELS.get(r["store"], r["store"])
        notes = []
        if len(by_size) > 1 and size_of(r):
            notes.append(gb(size_of(r)))
        if one_model and mixed and rams.get(r["store"]):
            notes.append(f"رام {rams[r['store']]}")
        lp, was = r["last_list_price"], ""
        if lp and lp > r["last_price"] and (lp - r["last_price"]) / lp >= 0.15 and any(
                st != r["store"] and r["last_price"] * 0.55 <= pr <= r["last_price"]
                for pr, st in cheapest_by_model.get(r["model_key"] or "", [])):
            notes.append("🎭 خصم وهمي")
        elif lp and lp >= r["last_price"] * 1.05:
            was = f" <s>{egp(lp)}</s>"
        if odd_note(r):
            notes.append(odd_note(r))
        if r is not best and time.time() - (r["last_seen"] or 0) > 86400:    # the first line already says its own age
            notes.append(seen_ago(r).strip(" ()").replace("السعر ده ", ""))
        if installments_only and plan_of(r):
            notes.append(installments.line(plan_of(r), r["last_price"], short=True, bank=bank))
        tail = f" · {' · '.join(notes)}" if notes else ""
        if one_model:
            lines.append(f'{n}. <a href="{html.escape(shop(r))}">{label}</a> — <b>{egp(r["last_price"])}</b>{was}{tail}')
        else:
            ar = exact_name(r["title"], _cat(r))
            lines.append(f'{n}. <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 45))}</a>'
                         + (f' <i>({html.escape(ar)})</i>' if ar else "")
                         + f' — <b>{egp(r["last_price"])}</b>{was} · {label}{tail}')
    if len(rows) > 60 and not one_model:
        lines.append("\n💡 زوّد كلمة عشان تضيّق البحث (الموديل، السعة، المقاس)")
    return "\n".join(lines)


def weekly_text(ch: dict, phones_only: bool = False) -> str | None:
    """Friday's summary of the week."""
    drops = [d for d in ch["drops"] if not phones_only or d[1]["category"] == "mobiles"]
    rises = [d for d in ch["rises"] if not phones_only or d[1]["category"] == "mobiles"]
    wins = ch["wins_phones"] if phones_only else ch["wins"]
    if not drops and not rises and not wins:
        return None
    lines = ["📅 <b>ملخص الأسبوع</b>", ""]
    if not drops:
        lines += ["📉 مفيش تخفيضات حقيقية كبيرة الأسبوع ده (خصم 10% أو أكتر وأقل سعر في 30 يوم).", ""]
    if drops:
        lines.append("📉 <b>أكبر تخفيضات حقيقية</b> (أقل سعر في 30 يوم):")
        for n, (pct, r, high) in enumerate(drops[:8], 1):
            lines.append(f'{n}. <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 60))}</a>\n'
                         f"    <b>{egp(r['last_price'])}</b> · {STORE_LABELS.get(r['store'], r['store'])}"
                         f" · كان {egp(high)} (−{pct:.0f}%)")
        lines.append("")
    if rises:
        lines.append("📈 <b>غليت الأسبوع ده:</b>")
        for pct, r, before in rises[:4]:
            lines.append(f"• {html.escape(short_title(r['title'], 50))}: {egp(before)} ← <b>{egp(r['last_price'])}</b> (+{pct:.0f}%)")
        lines.append("")
    models = ch["models_phones"] if phones_only else ch["models"]
    if wins:
        top = " · ".join(f"{STORE_LABELS.get(s, s)} {n}" for s, n in wins[:4])
        lines.append(f"🏪 <b>مين كان الأرخص أكتر</b> (من {models:,} {'موبايل' if phones_only else 'موديل'}): {top}")
    return "\n".join(lines)


def budget_text(budget, section: str | None, models: list[dict], limit: int = 10) -> str:
    """Answer to "what can I get for this money": the strongest choices in the range, one per model."""
    if budget.low is not None and budget.high is not None:
        rng = f"من {egp(budget.low)} لـ {egp(budget.high)}"
    elif budget.high is not None:
        rng = f"لحد {egp(budget.high)}"
    else:
        rng = f"من {egp(budget.low)} وطالع"
    what = "موبايلات" if section == "mobiles" else (section or budget.words)
    head = f"💸 <b>{html.escape(what)}</b>"
    if section and len(budget.words.split()) > 1:       # "سامسونج موبايل" -> موبايلات (سامسونج موبايل)
        head += f" ({html.escape(budget.words)})"
    lines = [f"{head} {rng}", f"لقيت {len(models):,} موديل في الميزانية دي", ""]
    if budget.high is not None:
        lines.append("<b>أقوى حاجات تقدر تجيبها</b> (الأغلى الأول، وكل موديل بأرخص متجر):")
    else:
        lines.append("<b>أرخص الموديلات في النطاق ده:</b>")
    for n, m in enumerate(models[:limit], 1):
        r = m["row"]
        others = len(m["stores"]) - 1
        tax = " · 🧾❌ مش مدفوع الضريبة" if r["tax"] == "unpaid" else ""
        was = f" <s>{egp(r['last_list_price'])}</s>" if r["last_list_price"] and r["last_list_price"] > r["last_price"] else ""
        more = f" (وفي {others} {'متجر' if others == 1 else 'متاجر'} تاني)" if others else ""
        lines.append(f'{n}. <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 70))}</a>\n'
                     f'    <b>{egp(r["last_price"])}</b>{was} · {STORE_LABELS.get(r["store"], r["store"])}{more}{tax}')
    if len(models) > limit:
        cheapest = min(models, key=lambda m: m["row"]["last_price"])["row"]
        lines.append(f'\n💰 أرخص حاجة في النطاق: <b>{egp(cheapest["last_price"])}</b> · '
                     f'{html.escape(short_title(cheapest["title"], 50))}')
        lines.append("💡 ضيّق البحث بماركة أو مواصفة، زي: <code>سامسونج 256 تحت 20 الف</code>")
    return "\n".join(lines)


def installment_digest_text(longer, tiers, bank: str | None = None) -> str | None:
    """The daily digest's installment part: plans that got longer today, and the strongest phone per payment."""
    if not longer and not tiers:
        return None
    lines = ["💳 <b>التقسيط بدون فوايد النهارده</b>" + (f" (بكارتك {html.escape(bank)})" if bank else "")]
    if longer:
        lines += ["", "📈 <b>تقسيط اتمد</b>:"]
        for r, before, after in longer:
            was = f"كان {before}" if before else "جديد"
            lines.append(f'   • <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 50))}</a>: '
                         f'لحد <b>{installments._months_word(after)}</b> ({was}) = '
                         f'{r["last_price"] / after:,.0f}/شهر · {STORE_LABELS.get(r["store"], r["store"])}')
    if tiers:
        lines += ["", "🗺️ <b>أقوى موبايل بكل قسط</b>:"]
        for tier, models in tiers:
            m = models[0]
            r = m["row"]
            lines.append(f'   • لحد {egp(tier)}: <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 40))}</a>'
                         f' ({m["monthly"]:,.0f} × {m["months"]})')
        lines.append("\nالتفاصيل: /taqseet")
    return "\n".join(lines)


def weekly_market_text(rank: dict, fakes: list[tuple], idx: dict) -> str:
    """The weekly report's market part: the price index, the cheapest stores and the fake-discount champions."""
    lines = ["📊 <b>السوق الأسبوع ده</b>"]
    if idx.get("windows"):
        label, days, median, mean, n, up, down = idx["windows"][-1]
        word = "غليت" if mean > 0.05 else ("رخصت" if mean < -0.05 else "ثابتة تقريبًا")
        lines.append(f"• أسعار الموبايلات {word} ({mean:+.2f}% {label}) · {down:,} نزل و{up:,} زاد")
    if rank.get("stores"):
        top = " · ".join(f"{STORE_LABELS.get(s, s)} {(w + t) / n * 100:.0f}%" for s, w, t, n, _ in rank["stores"][:3])
        lines.append(f"• أرخص متاجر (الأرخص في كام % من موبايلاته): {top}")
    worst = [(s, f, n) for s, f, n in fakes if f][:2]
    if worst:
        lines.append("• 🎭 أكتر خصومات وهمية: " + " · ".join(
            f"{STORE_LABELS.get(s, s)} {f / n * 100:.0f}%" for s, f, n in worst))
    lines.append("التفاصيل: /index · /rank · /fake")
    return "\n".join(lines) if len(lines) > 2 else ""


def trending_text(items: list[tuple]) -> str:
    """/trending: what people searched for most this week, with the cheapest offer now."""
    if not items:
        return "لسه مفيش بحث كفاية الأسبوع ده. ابدأ انت: اكتب اسم أي حاجة 🔎"
    lines = ["🔥 <b>الناس بتدور على إيه الأسبوع ده</b>", ""]
    for n, (q, count, row) in enumerate(items, 1):
        line = f"{n}. <b>{html.escape(q)}</b> ({count} بحث)"
        if row is not None:
            line += (f'\n    أرخص دلوقتي: <a href="{html.escape(shop(row))}">{egp(row["last_price"])}</a>'
                     f' في {STORE_LABELS.get(row["store"], row["store"])}')
        lines.append(line)
    lines.append("\n💡 دوس على أي اسم واكتبه عشان تشوف كل العروض. البحث بيتسجل من غير اسمك.")
    return "\n".join(lines)


def ranking_text(rank: dict, fakes: list[tuple] | None = None) -> str:
    """/rank: which store is cheapest most often for the phones several stores sell."""
    if not rank["stores"]:
        return "لسه مفيش موبايلات كفاية في أكتر من متجر عشان أرتب المتاجر."
    fake = {s: (f, n) for s, f, n in fakes or []}
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏪 <b>أرخص متجر موبايلات دلوقتي</b>",
             f"قارنت {rank['models']:,} موبايل بيتباع في أكتر من متجر (نفس الموديل والمساحة، مدفوع الضريبة):", ""]
    for n, (store, wins, ties, carried, gap) in enumerate(rank["stores"]):
        share = (wins + ties) / carried * 100
        mark = medals[n] if n < 3 else f"{n + 1}."
        line = (f"{mark} <b>{STORE_LABELS.get(store, store)}</b>: الأرخص في {share:.0f}% من موبايلاته "
                f"({wins + ties} من {carried})، وفي المتوسط أغلى من أرخص سعر بـ {gap:.1f}%")
        if store in fake and fake[store][0]:
            line += f" · 🎭 {fake[store][0] / fake[store][1] * 100:.0f}% من خصوماته الكبيرة وهمية"
        lines.append(line)
    lines += ["", "💡 ده متوسط: لموبايل معين اكتب اسمه وأنا أقولك أرخص متجر ليه بالظبط."]
    return "\n".join(lines)


def fake_text(fakes: list[dict], by_store: list[tuple], limit: int = 8) -> str:
    """/fake: big store discounts that other stores beat for the very same phone."""
    if not fakes:
        return "✅ مفيش خصومات وهمية واضحة على الموبايلات دلوقتي."
    lines = ["🎭 <b>خصومات وهمية على الموبايلات</b>",
             "المتجر كاتب خصم كبير، بس نفس الموبايل بنفس المساحة في متجر تاني بنفس السعر أو أرخص، "
             "يعني الخصم مش بيوفرلك حاجة:", ""]
    for n, f in enumerate(fakes[:limit], 1):
        r = f["row"]
        lines.append(f'{n}. <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 60))}</a>\n'
                     f'    {STORE_LABELS.get(r["store"], r["store"])}: مكتوب <b>خصم {f["claimed"]:.0f}%</b> '
                     f'(<s>{egp(f["was"])}</s> ← {egp(r["last_price"])})\n'
                     f'    بس في <a href="{html.escape(shop(f["other_url"]))}">{STORE_LABELS.get(f["other_store"], f["other_store"])}</a>'
                     f' بـ <b>{egp(f["other_price"])}</b> من غير "خصم"')
    if by_store:
        lines += ["", "🏪 <b>نسبة الخصومات الكبيرة (20%+) اللي طلعت وهمية في كل متجر</b>:"]
        for store, fake, checked in by_store:
            lines.append(f"   • {STORE_LABELS.get(store, store)}: {fake} من {checked} ({fake / checked * 100:.0f}%)")
    lines.append(f"\nلقيت {len(fakes)} خصم وهمي النهارده. تنبيهات البوت بتتحسب من الأسعار اللي شافها بنفسه، مش من الخصم اللي المتجر كاتبه.")
    return "\n".join(lines)


def market_text(idx: dict, limit: int = 4) -> str:
    """/index: did phone prices go up or down, by brand, and the biggest movers."""
    if not idx["windows"]:
        return "📊 لسه مفيش تاريخ أسعار كفاية عشان أحسب المؤشر، جرب بعد يوم."
    lines = ["📊 <b>مؤشر أسعار الموبايلات في مصر</b>",
             "(كل موبايل بنتابعه مقارن بسعره هو نفسه في نفس المتجر، مش متوسط عام)", ""]
    for label, days, median, mean, n, up, down in idx["windows"]:
        arrow = "🔺" if mean > 0.05 else ("🔻" if mean < -0.05 else "➖")
        word = "غليت" if mean > 0.05 else ("رخصت" if mean < -0.05 else "ثابتة تقريبًا")
        lines.append(f"{arrow} <b>{label}</b>: الأسعار {word} ({mean:+.2f}%) · "
                     f"{down:,} نزل · {up:,} زاد · من {n:,} عرض")
    if idx["brands"]:
        lines += ["", f"🏷️ <b>حسب الماركة</b> ({idx['windows'][-1][0]}):"]
        for b, ch, n in idx["brands"]:
            arrow = "🔺" if ch > 0.05 else ("🔻" if ch < -0.05 else "➖")
            lines.append(f"   {arrow} {html.escape(b.title())}: {ch:+.2f}% ({n} عرض)")
    downs = [m for m in idx["movers"] if m[2] < m[1]][:limit]
    ups = [m for m in reversed(idx["movers"]) if m[2] > m[1]][:limit]
    for title, group in (("💚 <b>أكتر حاجات نزلت</b>", downs), ("🔴 <b>أكتر حاجات غليت</b>", ups)):
        if group:
            lines += ["", title]
            for r, old, new in group:
                lines.append(f'   • <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 50))}</a> '
                             f'{egp(old)} ← <b>{egp(new)}</b> ({(new / old - 1) * 100:+.0f}%) · '
                             f'{STORE_LABELS.get(r["store"], r["store"])}')
    if idx["since"] and time.time() - idx["since"] < 7 * 86400:
        lines += ["", "ℹ️ البوت بيسجل الأسعار من أيام قليلة، فالأسبوع والشهر هيظهروا لوحدهم أول ما يبقى فيه تاريخ كفاية."]
    return "\n".join(lines)


def installment_map_text(tiers, bank: str | None = None) -> str:
    """/taqseet: the strongest phone you can split at 0% for each monthly amount."""
    card = f" بكارتك <b>{html.escape(bank)}</b>" if bank else ""
    lines = [f"🗺️ <b>خريطة التقسيط بدون فوايد</b>{card}",
             "أقوى موبايل تقدر تقسطه بكل مبلغ في الشهر (من غير ولا جنيه زيادة عن الكاش):", ""]
    for tier, models in tiers:
        lines.append(f"💳 <b>لحد {egp(tier)} في الشهر</b>")
        for m in models:
            r = m["row"]
            lines.append(f'   • <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 55))}</a>\n'
                         f'      {m["monthly"]:,.0f} × {installments._months_word(m["months"])} = {egp(r["last_price"])}'
                         f' · {STORE_LABELS.get(r["store"], r["store"])}')
    lines.append("")
    lines.append("📅 عايز مبلغ معين؟ اكتب: <code>موبايل قسطه 2200 في الشهر</code>")
    if not bank:
        lines.append("🏦 اختار بنك كارتك من /bank عشان أحسب على المدة اللي كارتك بياخدها")
    return "\n".join(lines)


def monthly_text(words: str, monthly: float, models: list[dict], plan_of, bank: str | None = None,
                 limit: int = 10) -> str:
    """Answer to "موبايل قسطه 2000 في الشهر": the strongest models whose interest-free plan fits the payment."""
    what = html.escape(words or "موبايلات")
    card = f" بكارتك <b>{html.escape(bank)}</b>" if bank else ""
    lines = [f"📅 <b>{what}</b> بقسط لحد <b>{egp(monthly)}</b> في الشهر، بدون فوايد ولا مصاريف{card}",
             f"لقيت {len(models):,} موديل", "", "<b>أقوى حاجات تقدر تقسطها</b> (الأغلى الأول):"]
    for n, m in enumerate(models[:limit], 1):
        r = m["row"]
        plan = plan_of(r)
        months = installments.bank_months(plan, bank) or plan[1]
        lines.append(f'{n}. <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 70))}</a>\n'
                     f'    <b>{r["last_price"] / months:,.0f} ج.م × {installments._months_word(months)}</b>'
                     f' = {egp(r["last_price"])} (نفس الكاش) · {STORE_LABELS.get(r["store"], r["store"])}')
    if not bank:
        lines.append("\n🏦 اختار بنك كارتك من /bank عشان أحسب على المدة اللي كارتك بياخدها بالظبط")
    return "\n".join(lines)


def keyword_alert_text(keyword: str, rows, previous: float | None, target: float | None) -> str:
    best = rows[0]
    head = (f"🎯 <b>{html.escape(keyword)}</b> وصل للسعر اللي طلبته!" if target and best["last_price"] <= target
            else f"🔔 <b>{html.escape(keyword)}</b> رخص!")
    lines = [head, "",
             f'💰 <b>{egp(best["last_price"])}</b> في {STORE_LABELS.get(best["store"], best["store"])}'
             + (f" (كان أرخص حاجة بـ {egp(previous)})" if previous else ""),
             f'<a href="{html.escape(shop(best))}">{html.escape(short_title(best["title"], 90))}</a>'
             + what_is(best["title"], _cat(best))]
    if len(rows) > 1:
        lines.append("\nوبعده:")
        for r in rows[1:4]:
            lines.append(f'• <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 60))}</a> — '
                         f'{egp(r["last_price"])} · {STORE_LABELS.get(r["store"], r["store"])}')
    return "\n".join(lines)


HELP_ALL = """أهلاً بيك في بوت العروض 🛒

البوت بيلف لوحده طول الوقت على <b>أمازون ونون وجوميا وبي تك ودريم 2000 وفودافون والشيخ وموبايلاتي و2B وأورنج وراية شوب وتريد لاين وكيمو ستور وXPRS</b>، على كل الأقسام: موبايلات، لابتوبات، شاشات، أجهزة منزلية، سوبرماركت، منظفات، تجميل، ملابس، لعب أطفال وغيرهم. بيسجل سعر كل منتج، وأول ما حاجة تنزل نزول حقيقي (مش خصم وهمي) يبعتلك.
📱 الموبايلات ليها أولوية، و⭐ سامسونج أكتر.

<b>🔎 اعرف سعر أي حاجة:</b> اكتب اسمها وخلاص، زي:
<code>ثلاجة توشيبا</code> أو <code>ايفون 16 برو</code> أو <code>قلاية هوائية</code>
هقولك أرخص سعر دلوقتي، والمتوسط، وأقل سعر شفناه، وأرخص سعر في كل متجر.

<b>💸 معاك ميزانية؟</b> قولها بالكلام، زي:
<code>موبايل سامسونج تحت 15000</code> · <code>لابتوب من 20 لـ 30 ألف</code> · <code>ثلاجة في حدود 25 الف</code>
هقولك أقوى حاجات تقدر تجيبها بالفلوس دي، كل موديل بأرخص متجر.

<b>🔔 خليني أتابعلك حاجة:</b>
<code>/watch شاشة سامسونج 55</code> ← هبعتلك كل ما أرخص واحدة ترخص
<code>/watch ايفون 16 برو 45000</code> ← هبعتلك أول ما توصل 45,000 أو أقل

<b>الأوامر:</b>
🏆 /top ← أحسن العروض في كل الأقسام · <code>/top موبايلات</code> أو <code>/top لابتوب</code> أو <code>/top تلفزيونات</code> أو <code>/top كله</code>
⚖️ <code>قارن S26 FE و A57</code> ← مقارنة جنب بعض
🏷️ <code>S26 بـ 45000 كويس؟</code> ← في محل وعرضوا عليك سعر؟ أقولك لقطة ولا غالي قصاد أرخص سعر أونلاين
📅 /week ← ملخص الأسبوع: أكبر تخفيضات حقيقية واللي غلي (وبيوصلك كل جمعة)
🆕 /new ← موبايلات جديدة نزلت السوق (وبيوصلك تنبيه أول ما واحد ينزل)
💳 اكتب <code>A57 تقسيط</code> ← بس العروض اللي ليها تقسيط بدون فوايد ولا مصاريف (أورنج، فودافون، موبايلاتي، 2B، دريم 2000)، ومكتوب جنب كل سعر لحد كام شهر من غير فوايد والقسط الشهري، والمدد التانية المتاحة
🌙 /night ← التنبيهات بالليل (من 12 لـ 8 الصبح) بتستنى وتوصلك في رسالة واحدة الصبح، أو خليها فورًا
🏦 /bank ← اختار بنك كارتك، وأقولك جنب كل عرض تقسيط بكارتك لحد كام شهر بدون فوايد
📅 <code>موبايل قسطه 2000 في الشهر</code> ← أقوى موبايلات تقسطها بدون فوايد بالمبلغ ده في الشهر
🗺️ /taqseet ← خريطة التقسيط: أقوى موبايل تقسطه بدون فوايد بكل مبلغ في الشهر
📊 /index ← مؤشر أسعار الموبايلات: السوق بيغلى ولا بيرخص، وحسب كل ماركة، وأكتر حاجات نزلت وغليت
🎭 /fake ← خصومات وهمية: متجر كاتب خصم كبير ونفس الموبايل أرخص في متجر تاني، ونسبتها في كل متجر
🏪 /rank ← مين أرخص متجر موبايلات: كل متجر أرخص في كام % من موبايلاته
🔥 /trending ← الناس بتدور على إيه الأسبوع ده، وأرخص سعر لكل حاجة
📱 /app ← تطبيق الأسعار جوه تليجرام: كل موبايل بأسعاره في كل المتاجر، وخريطة التقسيط، والسوق
🔍 في أي شات اكتب <code>@MobileDealsEG_bot A26</code> وابعت السعر لصاحبك
🔔 ابعت لينك منتج خلصان وهقولك أول ما يرجع
🎟️ /coupons ← أكواد الخصم الشغالة (مترتبة من الأكبر)
📋 /list ← اللي بتتابعه
📉 /drop ← أقل نسبة نزول تستاهل تنبيه
🧭 /scope ← تنبيهات لكل المنتجات ولا الموبايلات بس
🏪 /stores ← اختار المتاجر
📊 /status ← البوت شغال من فين وبيراقب كام منتج
⏸️ /pause و ▶️ /resume ← وقف أو شغّل التنبيهات

🌙 كل يوم الساعة 8 بالليل: ملخص أحسن العروض."""


def upgrade_text(pairs: list[dict], limit: int = 10) -> str:
    """⏭ "don't buy the old one": the newer phone for the same money."""
    if not pairs:
        return "⏭ دلوقتي مفيش موبايل الجيل الجديد منه بنفس سعر القديم. هبص تاني بعدين."
    lines = ["⏭ <b>متشتريش القديم!</b> الجيل الجديد بنفس السعر أو أرخص أو بفرق صغير:", ""]
    for x in pairs[:limit]:
        store = STORE_LABELS.get(x["s"], x["s"])
        how = (f"أرخص بـ {-x['d']:,.0f}" if x["d"] < 0 else "بنفس السعر" if x["d"] == 0
               else f"بـ {x['d']:,.0f} زيادة بس")
        lines.append(f"• بدل {html.escape(short_title(x['old'], 40))} ({x['op']:,.0f})\n"
                     f"  ← <a href=\"{html.escape(shop(x['u']), quote=True)}\">{html.escape(short_title(x['new'], 40))}</a> "
                     f"{x['np']:,.0f} في {html.escape(store)} <i>({how})</i>")
    return "\n".join(lines)


def drops_digest_text(drops: list[dict], limit: int = 6) -> str | None:
    """📉 the day's real price cuts, for the evening message."""
    if not drops:
        return None
    lines = [f"📉 <b>نزلت النهارده</b> — المتجر الأرخص نزّل سعره هو نفسه عن امبارح ({len(drops)} موبايل):", ""]
    for x in drops[:limit]:
        store = STORE_LABELS.get(x["s"], x["s"])
        lines.append(f"• <a href=\"{html.escape(shop(x['u']), quote=True)}\">{html.escape(short_title(x['t'], 40))}</a>\n"
                     f"  {x['now']:,.0f} ج.م في {html.escape(store)} <i>(كان {x['before']:,.0f}، −{x['pct']:.0f}%)</i>")
    if len(drops) > limit:
        lines.append(f"\nوالباقي في تبويب العروض ← 📉 نزلت النهارده في التطبيق.")
    return "\n".join(lines)


def offer_text(title: str, offered: float, best: float, store: str, n_stores: int, low30: float | None,
               tax_unpaid: bool = False, phone: bool = True) -> str:
    """'S26 بـ 45000 كويس؟': a price someone offered you, next to the cheapest price online."""
    d = offered - best
    pct = d / best * 100 if best else 0
    if offered > best * 2.5 or offered < best * 0.25:   # a whole different thing ("زيت بـ 5000" found gear oil)
        return "\n".join([f"🏷️ عارضين عليك: <b>{egp(offered)}</b>", "",
                          f"🤔 أقرب حاجة لقيتها: {html.escape(title)} بـ <b>{egp(best)}</b> في {html.escape(store)}",
                          "الفرق كبير أوي، فغالبًا ده منتج تاني. اكتب الاسم والموديل بالظبط، زي: "
                          "<code>S26 Ultra 512 بـ 60000 كويس؟</code>"])
    if offered < best * 0.7:
        head = (f"⚠️ <b>أرخص من السوق بكتير</b> ({abs(pct):.0f}% تحت أرخص سعر أونلاين)\n"
                "اتأكد قبل ما تدفع: مش مستعمل ولا متجدد؟ نسخة رسمية بضمان؟ الرام والمساحة نفس اللي فاكره؟ الضريبة مدفوعة؟")
    elif d <= 0:
        head = f"🔥 <b>لقطة!</b> أرخص من أرخص سعر أونلاين بـ {egp(-d)}"
        if pct < -5:
            head += "\nبس اتأكد إنه جديد بضمان الوكيل والضريبة مدفوعة"
    elif pct <= 3:
        head = f"✅ <b>سعر كويس</b>: قريب جدًا من أرخص سعر أونلاين (الفرق {egp(d)} بس)"
    elif pct <= 8:
        head = f"🟡 <b>مقبول</b>، بس أغلى من أونلاين بـ {egp(d)} ({pct:.0f}%)"
    else:
        head = f"🔴 <b>غالي</b>: أغلى من أونلاين بـ {egp(d)} ({pct:.0f}%)"
    lines = [f"🏷️ عارضين عليك: <b>{egp(offered)}</b>", f"{'📱' if phone else '📦'} {html.escape(title)}", "", head, "",
             f"💰 أرخص سعر أونلاين: <b>{egp(best)}</b> في {html.escape(store)} (من {stores_word(n_stores)})"]
    if low30 and low30 < best - 1:
        lines.append(f"📉 أقل سعر في آخر 30 يوم: {egp(low30)}")
    if tax_unpaid:
        lines.append("🧾 أرخص سعر أونلاين ده لنسخة مش مدفوعة الضريبة، فقارنه بحذر")
    if d > 0 and pct > 3:
        lines.append(f"💬 قول للبياع إن {html.escape(store)} بيبيعه بـ {egp(best)}، يمكن ينزل")
    if phone:
        lines.append("ℹ️ اتأكد إن الرام والمساحة نفس اللي بتقارن بيه")
    return "\n".join(lines)


# what a new user needs first; everything else is one button away (HELP_ALL)
HELP = """أهلاً بيك 👋 أنا بلف على 14 متجر طول الوقت وأقولك أرخص سعر، وأبعتلك أول ما حاجة تنزل بجد (مش خصم وهمي).

🔎 <b>اكتب اسم أي حاجة</b>: <code>A57</code> · <code>ايفون 17 برو</code> · <code>ثلاجة توشيبا</code>
💸 <b>معاك ميزانية؟</b> <code>سامسونج تحت 15 الف</code>
💳 <b>بالقسط؟</b> <code>موبايل قسطه 1500 في الشهر</code>
🏷️ <b>في محل؟</b> <code>S26 بـ 45000 كويس؟</code>
🔔 <b>تابعلي حاجة:</b> <code>/watch ايفون 17 45000</code>

📱 /app ← كل الموبايلات وأسعارها في كل المتاجر
🏦 /bank ← اختار بنك كارتك عشان التقسيط"""
