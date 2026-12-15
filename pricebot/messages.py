"""Arabic message text for deal alerts and price history."""
from __future__ import annotations

import html
import re
import time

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


def compare_lines(p: Product, d: DealInfo) -> list[str]:
    if not d.others:
        return ["🔎 مش لاقيين نفس الموبايل في متجر تاني نقارن بيه"]
    others = " · ".join(f"{STORE_LABELS.get(s, s)} {egp(pr)}" for s, pr, _ in sorted(d.others, key=lambda o: o[1]))
    out = [f"🔎 نفس الموبايل: {others}"]
    if d.vs_others is not None and d.vs_others >= 3:
        out.append(f"✅ أرخص من أقل سعر في باقي المتاجر بـ {d.vs_others:.0f}%")
    elif d.vs_others is not None and d.vs_others <= -3:
        out.append(f"⚠️ أغلى من متجر تاني بـ {-d.vs_others:.0f}%")
    if d.claimed_discount >= 15 and d.claim_verified is False:
        out.append(f"⚠️ خصم الـ {d.claimed_discount:.0f}% اللي المتجر كاتبه مش حقيقي: الموبايل بيتباع بنفس السعر تقريباً في مكان تاني")
    return out


def deal_text(p: Product, d: DealInfo, reason: str = "") -> str:
    title = html.escape(p.title[:180])
    lines = [f'{d.fire} <a href="{html.escape(p.url)}"><b>{title}</b></a>', ""]
    if reason:
        lines += [reason, ""]
    lines.append(f"💰 السعر دلوقتي: <b>{egp(p.price)}</b>")
    if d.avg30:
        lines.append(f"📊 متوسط آخر 30 يوم: {egp(d.avg30)}"
                     + (f"  (أقل بـ <b>{d.drop_vs_avg:.0f}%</b>)" if d.drop_vs_avg >= 1 else ""))
    if d.prev and d.drop_vs_prev >= 1:
        lines.append(f"↘️ كان من شوية: {egp(d.prev)}  (نزل {d.drop_vs_prev:.0f}%)")
    if d.is_all_time_low:
        lines.append("🏆 <b>أقل سعر شفناه للمنتج ده!</b>")
    if d.fake_discount and p.list_price:
        lines.append(f"⚠️ المتجر كاتب إنه كان بـ {egp(p.list_price)} "
                     "بس احنا عمرنا ما شفناه بالسعر ده (خصم وهمي)")
    elif d.claimed_discount >= 5 and p.list_price:
        lines.append(f"🏷️ قبل الخصم حسب المتجر: {egp(p.list_price)} (-{d.claimed_discount:.0f}%)")
    if p.coupon:
        after = f" ← بعد الكوبون: <b>{egp(p.coupon_price)}</b>" if p.coupon_price else ""
        text, _, code = p.coupon.partition(" — الكود: ")
        code_txt = f" — الكود: <code>{html.escape(code)}</code>" if code else ""
        lines.append(f"🎟️ {html.escape(text)}{code_txt}{after}")
        if not p.coupon_price:
            lines.append("   ⚠️ الكوبون ده ليه حد أقصى مش مكتوب، وغالباً بيبقى صغير على الموبايلات. جربه في السلة الأول.")
    lines += compare_lines(p, d)
    lines.append(tax_line(d.tax))
    lines.append(f"🏪 {STORE_LABELS.get(p.store, p.store)}"
                 + (f" · {html.escape(p.seller)}" if p.seller else ""))
    return "\n".join(lines)


def history_text(title: str, rows, now: int | None = None) -> str:
    now = now or int(time.time())
    prices = [r["price"] for r in rows]
    if not prices:
        return "لسه مفيش تاريخ أسعار للمنتج ده."
    days = max(1, round((now - rows[0]["ts"]) / DAY))
    return "\n".join([
        f"📈 <b>تاريخ السعر</b> — {html.escape(title[:120])}",
        "",
        f"<code>{sparkline(prices)}</code>",
        f"أقل سعر: {egp(min(prices))}",
        f"أعلى سعر: {egp(max(prices))}",
        f"المتوسط: {egp(sum(prices) / len(prices))}",
        f"دلوقتي: {egp(prices[-1])}",
        f"({len(prices)} قراءة على مدار {days} يوم)",
    ])


STORE_HOME = {"amazon": "https://www.amazon.eg", "noon": "https://www.noon.com/egypt-ar/",
              "jumia": "https://www.jumia.com.eg"}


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
TRIED = {"OM30": "اتجرب على موبايل بـ 9,199: خصم 25 ج.م بس 👎"}


def codes_text(codes, title: str = "🎟️ <b>أكواد الخصم الشغالة دلوقتي</b>") -> str:
    lines = [title, "(دوس على الكود عشان تنسخه — مترتبين من أكبر خصم حقيقي)", ""]
    for c in sorted(codes, key=_code_rank):
        home = STORE_HOME.get(c["store"], "")
        name = STORE_LABELS.get(c["store"], c["store"])
        store = f'<a href="{home}">{name}</a>' if home else name
        lines.append(f"🏪 <b>{store}</b> — الكود: <code>{html.escape(c['code'])}</code>")
        if c["details"]:
            lines.append(f"    {html.escape(c['details'][:200])}")
        cap = code_cap(c["details"])
        if c["code"] in TRIED:
            lines.append(f"    🧪 {TRIED[c['code']]}")
        elif cap:
            lines.append(f"    💰 أقصى توفير: <b>{egp(int(cap))}</b>")
        else:
            lines.append("    ⚠️ الحد الأقصى للخصم مش مكتوب، جربه في السلة قبل ما تعتمد عليه.")
        lines.append("")
    lines.append("\n⚠️ الأكواد دي جاية من مواقع كوبونات (Pricena وcodezmart وcode-khasem). اتأكد من الخصم في صفحة الدفع قبل ما تكمّل. أكواد البنوك محتاجة كارت البنك ده.")
    return "\n".join(lines)


def coupon_digest_text(store_label: str, coupon: str, phones, favorites=()) -> str:
    fav = [p for p in phones if (p.brand or "") in favorites]
    text, _, code = coupon.partition(" — الكود: ")
    code_txt = f"\n🔑 الكود: <code>{html.escape(code)}</code> (دوس عليه تنسخه)" if code else ""
    lines = [f"🎟️ <b>{html.escape(text)}</b> — {store_label}{code_txt}",
             f"شغال على {len(phones)} موبايل" + (f"، منهم {len(fav)} سامسونج ⭐" if fav else ""), ""]
    for n, p in enumerate(phones[:10], 1):
        after = f" ← <b>{egp(p.coupon_price)}</b> بعد الكوبون" if p.coupon_price else ""
        lines.append(f'{n}. <a href="{html.escape(p.url)}">{html.escape(p.title[:60])}</a>\n    {egp(p.price)}{after}')
    if len(phones) > 10:
        lines.append(f"\n... و{len(phones) - 10} موبايل كمان")
    return "\n".join(lines)


HELP = """أهلاً بيك في بوت عروض الموبايلات 📱

البوت بيلف لوحده كل نص ساعة على كل الموبايلات في جوميا وأمازون، ويسجل سعر كل موبايل. أول ما سعر موبايل ينزل نزول حقيقي عن اللي كان بيتباع بيه، أو يظهر عليه كوبون جامد، يبعتلك على طول.
⭐ سامسونج ليها أولوية: بتتبعت حتى لو النزول أقل شوية.
🎟️ أي كوبون جديد على الموبايلات بيوصلك أول ما يظهر، و🏆 كل يوم الساعة 8 بالليل بيوصلك ملخص أحسن 10 عروض.

<b>الأوامر:</b>
🏆 /top ← أحسن عروض الموبايلات دلوقتي
🎟️ /coupons ← الكوبونات الشغالة على الموبايلات
⭐ <code>/top samsung</code> ← أحسن عروض سامسونج بس
📉 /drop ← أقل نسبة نزول تستاهل تنبيه
🏪 /stores ← اختار المتاجر
📊 /status ← البوت بيراقب كام موبايل وآخر لفة امتى
⏸️ /pause و ▶️ /resume ← وقف أو شغّل التنبيهات

(لو عايز تتابع منتج معين: ابعت اللينك بتاعه، أو <code>/track لينك 15000</code>)"""
