"""Telegram side: commands, buttons and sending alerts."""
from __future__ import annotations

import html
import logging
import re
import time
from datetime import time as dtime
from zoneinfo import ZoneInfo

import httpx
from telegram import InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup as Kb
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

from .config import Config
from .db import ALL_STORES, DB
from .deals import DAY, DealInfo
from .messages import HELP, TAX_LABELS, codes_text, coupon_digest_text, deal_text, egp, history_text
from .scanner import Scanner
from .stores.couponsites import CouponSites
from .stores import STORE_LABELS, Amazon, Jumia, Noon, Phones7, Product, StoreBlocked, StoreUnavailable

log = logging.getLogger(__name__)
URL_RE = re.compile(r"https?://\S+")
DROP_CHOICES = [10, 15, 20, 30, 40, 50]


class PriceBot:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.db = DB(cfg.db_path)
        self.http = httpx.AsyncClient(http2=False)
        self.stores = {
            "amazon": Amazon(self.http, cfg.amazon_tag or None),
            "jumia": Jumia(self.http, cfg.bot_contact),
            "noon": Noon(self.http, cfg.bot_contact),
            "phones7": Phones7(self.http, cfg.bot_contact),
            "couponsites": CouponSites(self.http, cfg.bot_contact),
        }
        self.app = Application.builder().token(cfg.bot_token).post_init(self._set_menu).build()
        self.scanner = Scanner(cfg, self.db, self.stores, self.send_deal)
        self._register()

    # ---------- sending ----------
    def deal_keyboard(self, p: Product) -> Kb:
        url = self.stores[p.store].affiliate_url(p)
        return Kb([
            [Btn(f"🛒 افتح على {STORE_LABELS.get(p.store, p.store)}", url=url)],
            [Btn("🎯 تابع المنتج", callback_data=f"tw:{p.key}"),
             Btn("📈 تاريخ السعر", callback_data=f"hist:{p.key}")],
        ])

    async def send_deal(self, chat_id, p: Product, d: DealInfo, reason: str = "") -> None:
        text = deal_text(p, d, reason)
        kb = self.deal_keyboard(p)
        if p.image and len(text) <= 1000:
            try:
                await self.app.bot.send_photo(chat_id, p.image, caption=text,
                                              parse_mode=ParseMode.HTML, reply_markup=kb)
                return
            except Exception as e:  # bad image URL etc. -> plain text
                log.info("photo failed, sending text: %s", e)
        await self.app.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML,
                                        reply_markup=kb, disable_web_page_preview=True)

    # ---------- commands ----------
    def _register(self) -> None:
        a = self.app
        a.add_handler(CommandHandler(["start", "help"], self.cmd_start))
        a.add_handler(CommandHandler("track", self.cmd_track))
        a.add_handler(CommandHandler("top", self.cmd_top))
        a.add_handler(CommandHandler("coupons", self.cmd_coupons))
        a.add_handler(CommandHandler("status", self.cmd_status))
        a.add_handler(CommandHandler("list", self.cmd_list))
        a.add_handler(CommandHandler("stores", self.cmd_stores))
        a.add_handler(CommandHandler("drop", self.cmd_drop))
        a.add_handler(CommandHandler("pause", self.cmd_pause))
        a.add_handler(CommandHandler("resume", self.cmd_resume))
        a.add_handler(CallbackQueryHandler(self.on_button))
        a.add_handler(MessageHandler(filters.TEXT & filters.Regex(URL_RE) & ~filters.COMMAND, self.on_link))
        jq = a.job_queue
        jq.run_repeating(self.heartbeat, 300, first=5, name="heartbeat")
        jq.run_daily(self.daily_digest, dtime(20, 0, tzinfo=ZoneInfo("Africa/Cairo")), name="daily")
        jq.run_repeating(self.crawl_job, self.cfg.crawl_minutes * 60, first=15,
                         name="crawl", job_kwargs={"max_instances": 1, "coalesce": True})
        jq.run_repeating(lambda c: self.scanner.scan_watches(), self.cfg.watch_minutes * 60, first=60,
                         name="watches", job_kwargs={"max_instances": 1, "coalesce": True})

    async def cmd_start(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        user = self.db.ensure_user(u.effective_chat.id)
        await u.message.reply_text(HELP, parse_mode=ParseMode.HTML)
        await self.scanner.send_coupon_digests(self.send_coupons, users=[user])

    async def _track(self, u: Update, url: str, target: float | None) -> None:
        chat = u.effective_chat.id
        self.db.ensure_user(chat)
        store = self.scanner.store_for_url(url)
        if store is None:
            await u.message.reply_text("اللينك ده مش من أمازون أو جوميا أو نون 🤔")
            return
        wait = await u.message.reply_text("⏳ بجيب السعر...")
        try:
            p, d = await self.scanner.check_product(url)
        except StoreUnavailable:
            await wait.edit_text(f"{store.label} لسه مش متوصّل بالبوت. جوميا وأمازون شغالين.")
            return
        except StoreBlocked:
            await wait.edit_text(f"{store.label} موقف الطلبات شوية، جرب كمان ساعة.")
            return
        except Exception as e:
            log.warning("track failed: %s", e)
            await wait.edit_text("حصلت مشكلة وأنا بجيب السعر، جرب تاني كمان شوية.")
            return
        if p is None:
            await wait.edit_text("مش لاقي سعر للمنتج ده (ممكن يكون خلصان من المخزن).")
            return
        self.db.add_watch(chat, p.key, target)
        rows = self.db.history(p.key, 0)
        msg = [f"✅ بتابع: <b>{html.escape(p.title[:150])}</b>",
               f"💰 السعر دلوقتي: <b>{egp(p.price)}</b>"]
        if target:
            msg.append(f"🎯 هبعتلك أول ما يوصل {egp(target)} أو أقل")
        else:
            msg.append("🔔 هبعتلك أول ما سعره ينزل")
        if len(rows) > 1:
            msg.append(f"📊 أقل سعر شفناه: {egp(min(r['price'] for r in rows))}")
        await wait.edit_text("\n".join(msg), parse_mode=ParseMode.HTML,
                             reply_markup=self.deal_keyboard(p), disable_web_page_preview=True)

    async def cmd_track(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        text = " ".join(c.args)
        m = URL_RE.search(text)
        if not m:
            await u.message.reply_text("ابعت كده: /track لينك_المنتج 1500\n(الرقم اختياري: السعر اللي عايزه)")
            return
        rest = text.replace(m.group(0), "")
        nums = re.findall(r"\d[\d,]*", rest)
        target = float(nums[0].replace(",", "")) if nums else None
        await self._track(u, m.group(0), target)

    async def on_link(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        await self._track(u, URL_RE.search(u.message.text).group(0), None)

    async def _set_menu(self, app) -> None:
        from telegram import BotCommand
        await app.bot.set_my_commands([
            BotCommand("top", "أحسن عروض الموبايلات دلوقتي"),
            BotCommand("coupons", "الكوبونات الشغالة على الموبايلات"),
            BotCommand("drop", "أقل نسبة نزول تستاهل تنبيه"),
            BotCommand("stores", "اختار المتاجر"),
            BotCommand("status", "حالة البوت"),
            BotCommand("pause", "وقف التنبيهات"),
            BotCommand("resume", "شغّل التنبيهات"),
        ])

    # ---------- jobs ----------
    async def heartbeat(self, c) -> None:
        """Tell the GitHub Actions copy we are on, so it stays quiet (needs GH_TOKEN + GH_REPO)."""
        import os
        token, repo = os.getenv("GH_TOKEN", ""), os.getenv("GH_REPO", "")
        if not (token and repo):
            return
        try:
            r = await self.http.patch(
                f"https://api.github.com/repos/{repo}/actions/variables/LAPTOP_SEEN",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                json={"name": "LAPTOP_SEEN", "value": str(int(time.time()))}, timeout=30)
            if r.status_code == 404:   # variable not created yet
                await self.http.post(f"https://api.github.com/repos/{repo}/actions/variables",
                                     headers={"Authorization": f"Bearer {token}"},
                                     json={"name": "LAPTOP_SEEN", "value": str(int(time.time()))}, timeout=30)
        except Exception as e:
            log.info("heartbeat failed: %s", e)

    async def crawl_job(self, c) -> None:
        await self.scanner.crawl_all()
        if self.scanner.new_codes:
            for u in self.db.users():
                mine = [c for c in self.scanner.new_codes if c["store"] in u["stores"].split(",")]
                if mine:
                    try:
                        await self.app.bot.send_message(u["chat_id"], codes_text(mine, "🆕🎟️ <b>كود خصم جديد ظهر!</b>"),
                                                        parse_mode=ParseMode.HTML, disable_web_page_preview=True)
                    except Exception:
                        log.exception("code alert failed")
        await self.scanner.send_coupon_digests(self.send_coupons)

    async def daily_digest(self, c) -> None:
        for u in self.db.users():
            try:
                text, kb = self.top_message(None)
                if kb:
                    await self.app.bot.send_message(u["chat_id"], "🌙 ملخص النهارده\n\n" + text,
                                                    parse_mode=ParseMode.HTML, reply_markup=kb,
                                                    disable_web_page_preview=True)
            except Exception:
                log.exception("daily digest failed for %s", u["chat_id"])

    async def send_coupons(self, chat_id, store, coupon, phones) -> None:
        text = coupon_digest_text(STORE_LABELS.get(store, store), coupon, phones, self.cfg.favorite_brands)
        rows = [[Btn(f"{n}. 🛒 {p.title[:30]}", url=self.stores[store].affiliate_url(p))]
                for n, p in enumerate(phones[:5], 1)]
        await self.app.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML,
                                        reply_markup=Kb(rows), disable_web_page_preview=True)

    def top_message(self, brand: str | None) -> tuple[str, Kb | None]:
        deals = self.scanner.top_deals(brand, limit=10)
        if not deals:
            if not self.scanner.last_run:
                return "⏳ البوت بيعمل أول لفة على المتاجر دلوقتي (حوالي دقيقتين). جرب /top كمان شوية.", None
            return "مفيش عروض على الموبايلات دي دلوقتي. أول ما يظهر عرض هبعتلك 🔔", None
        lines = [f"🏆 <b>أحسن عروض الموبايلات دلوقتي</b>" + (f" — {html.escape(brand)}" if brand else ""), ""]
        rows = []
        for n, (p, d) in enumerate(deals, 1):
            save = self.scanner.saving_pct(p, d)
            if d.has_history and d.best_drop >= save:
                why = f"📉 نزل {save:.0f}%"
            elif p.coupon_price and (p.price - p.coupon_price) / p.price * 100 >= save - 0.1:
                why = f"🎟️ {egp(p.coupon_price)} بالكوبون"
            elif d.vs_others is not None and d.vs_others >= save - 0.1:
                why = f"✅ أرخص من باقي المتاجر بـ {d.vs_others:.0f}%"
            elif d.claim_verified:
                why = f"✅ خصم {d.claimed_discount:.0f}% (اتأكدنا)"
            else:
                why = f"❓ خصم {d.claimed_discount:.0f}% حسب المتجر (مش لاقيين مقارنة)"
            star = "⭐ " if (p.brand or "") in self.cfg.favorite_brands else ""
            other = d.cheapest_other
            cmp_txt = f"\n    🔎 {STORE_LABELS.get(other[0], other[0])}: {egp(other[1])}" if other else ""
            tax = {"paid": " · 🧾✅ مدفوع الضريبة", "unpaid": " · 🧾❌ مش مدفوع"}.get(d.tax or "", " · 🧾❓ الضريبة مش مكتوبة")
            lines.append(f'{n}. {star}<a href="{html.escape(p.url)}">{html.escape(p.title[:65])}</a>\n'
                         f"    💰 <b>{egp(p.price)}</b> · {STORE_LABELS[p.store]}\n    {why}{tax}{cmp_txt}")
            rows.append([Btn(f"{n}. 🛒 {p.title[:28]}", url=self.stores[p.store].affiliate_url(p))])
        return "\n".join(lines), Kb(rows)

    async def cmd_top(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        self.db.ensure_user(u.effective_chat.id)
        brand = (c.args[0].lower() if c.args else None)
        brand = {"سامسونج": "samsung", "ايفون": "apple", "آيفون": "apple", "شاومي": "xiaomi"}.get(brand, brand)
        text, kb = self.top_message(brand)
        await u.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb,
                                   disable_web_page_preview=True)

    async def cmd_coupons(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        user = self.db.ensure_user(u.effective_chat.id)
        stores = user["stores"].split(",")
        codes = [c for c in self.db.codes() if c["store"] in stores]
        if codes:
            await u.message.reply_text(codes_text(codes), parse_mode=ParseMode.HTML,
                                       disable_web_page_preview=True)
        groups = self.scanner.coupon_groups()
        if not groups and not codes:
            await u.message.reply_text("مفيش كوبونات شغالة على الموبايلات دلوقتي. أول ما يظهر كوبون هبعتلك 🎟️")
            return
        for (store, coupon), phones in groups.items():
            if store in user["stores"].split(","):
                await self.send_coupons(u.effective_chat.id, store, coupon, phones)

    async def cmd_status(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        st = self.db.stats()
        lr = self.scanner.last_run
        lines = ["📊 <b>حالة البوت</b>",
                 f"📱 موبايلات بنراقبها: {st['mobiles']:,}",
                 f"📦 كل المنتجات: {st['products']:,}",
                 f"🧾 قراءات أسعار محفوظة: {st['points']:,}"]
        if lr:
            mins = round((time.time() - lr["at"]) / 60)
            lines.append(f"🔄 آخر لفة: من {mins} دقيقة ({lr['mobiles']} موبايل في {lr['seconds']} ثانية، "
                         f"{lr['alerts']} تنبيه)")
            if lr.get("blocked"):
                lines.append("⏳ متوقف مؤقتاً: " + "، ".join(lr["blocked"]))
        else:
            lines.append("🔄 أول لفة شغالة دلوقتي...")
        import os
        if os.getenv("RUNNER") == "cloud":
            lines.append("☁️ شغال دلوقتي من: <b>السحابة (GitHub)</b>، يعني اللابتوب مقفول. "
                         "جوميا كاملة + نون وأمازون من phones7، والرد على الرسايل كل ربع ساعة.")
        else:
            lines.append("💻 شغال دلوقتي من: <b>اللابتوب</b>، يعني كل المتاجر والأكواد شغالة والرد فوري.")
        await u.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

    async def cmd_list(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        chat = u.effective_chat.id
        ws, ks = self.db.watches(chat), self.db.keywords(chat)
        if not ws and not ks:
            await u.message.reply_text("مش متابع منتج معين. البوت بيراقب كل الموبايلات لوحده، وتقدر تشوف أحسنها بـ /top")
            return
        rows, lines = [], []
        if ws:
            lines.append("<b>🎯 منتجات بتتابعها:</b>")
            for w in ws:
                t = f" ← هدفك {egp(w['target'])}" if w["target"] else ""
                lines.append(f"• {html.escape(w['title'][:60])} — {egp(w['last_price'])}{t}")
                rows.append([Btn(f"❌ {w['title'][:30]}", callback_data=f"rmw:{w['key']}")])
        if ks:
            lines.append("\n<b>🔎 كلمات بتتابعها:</b>")
            for k in ks:
                lines.append(f"• {html.escape(k['keyword'])}")
                rows.append([Btn(f"❌ {k['keyword'][:30]}", callback_data=f"rmk:{k['id']}")])
        await u.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=Kb(rows))

    def stores_kb(self, chat: int) -> Kb:
        on = self.db.ensure_user(chat)["stores"].split(",")
        return Kb([[Btn(("✅ " if s in on else "❌ ") + STORE_LABELS[s], callback_data=f"st:{s}")]
                   for s in ALL_STORES.split(",")])

    async def cmd_stores(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        await u.message.reply_text("اختار المتاجر اللي عايز عروضها:",
                                   reply_markup=self.stores_kb(u.effective_chat.id))

    def drop_kb(self, chat: int) -> Kb:
        cur = self.db.ensure_user(chat)["min_drop"]
        btns = [Btn(("• " if v == cur else "") + f"{v}%", callback_data=f"dr:{v}") for v in DROP_CHOICES]
        return Kb([btns[:3], btns[3:]])

    async def cmd_drop(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        await u.message.reply_text("أقل نسبة نزول في السعر تستاهل أبعتلك عليها:",
                                   reply_markup=self.drop_kb(u.effective_chat.id))

    async def cmd_pause(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        self.db.ensure_user(u.effective_chat.id)
        self.db.set_user(u.effective_chat.id, paused=1)
        await u.message.reply_text("⏸️ وقفت التنبيهات. /resume ترجعها.")

    async def cmd_resume(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        self.db.ensure_user(u.effective_chat.id)
        self.db.set_user(u.effective_chat.id, paused=0)
        await u.message.reply_text("▶️ التنبيهات رجعت.")

    # ---------- buttons ----------
    async def on_button(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        q = u.callback_query
        chat = q.message.chat.id
        action, _, arg = q.data.partition(":")
        if action == "tw":
            self.db.ensure_user(chat)
            self.db.add_watch(chat, arg, None)
            await q.answer("✅ هبعتلك لما سعره ينزل")
        elif action == "hist":
            prod = self.db.product(arg)
            rows = self.db.history(arg, 0)
            await q.answer()
            await c.bot.send_message(chat, history_text(prod["title"] if prod else arg, rows),
                                     parse_mode=ParseMode.HTML)
        elif action == "rmw":
            self.db.remove_watch(chat, arg)
            await q.answer("اتشال ✅")
        elif action == "rmk":
            self.db.remove_keyword_id(chat, int(arg))
            await q.answer("اتشالت ✅")
        elif action == "st":
            on = self.db.ensure_user(chat)["stores"].split(",")
            on = [s for s in on if s != arg] if arg in on else on + [arg]
            self.db.set_user(chat, stores=",".join(s for s in ALL_STORES.split(",") if s in on))
            await q.answer()
            await q.edit_message_reply_markup(self.stores_kb(chat))
        elif action == "dr":
            self.db.ensure_user(chat)
            self.db.set_user(chat, min_drop=int(arg))
            await q.answer(f"تمام: {arg}% أو أكتر")
            await q.edit_message_reply_markup(self.drop_kb(chat))
        else:
            await q.answer()

    def run(self) -> None:
        self.app.run_polling(allowed_updates=Update.ALL_TYPES)
