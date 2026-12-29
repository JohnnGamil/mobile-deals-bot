"""Telegram side: commands, buttons and sending alerts."""
from __future__ import annotations

import asyncio
import dataclasses
import html
import json
import logging
import os
import random
import re
import time
from urllib.parse import quote
from datetime import time as dtime
from zoneinfo import ZoneInfo

import httpx
from telegram import InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup as Kb
from telegram import Update, WebAppInfo
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

from .telegram_request import SteadyRequest
from .config import Config
from .links import shop
from .verify import product_key
from . import installments
from .db import ALL_STORES, DB
from .deals import DAY, DealInfo
from .catalog import short_title, SECTION_NAMES, find_section, normalize_brand
from .words import count
from .messages import (offer_text, stores_word, seen_ago, trending_text, weekly_market_text, fake_text, ranking_text, installment_digest_text, market_text, monthly_text, installment_map_text, HELP, HELP_ALL, codes_text, coupon_digest_text, deal_text, egp, history_text,
                       keyword_alert_text, hot_text, price_text, ready, ready_first, budget_text)
from .scanner import Scanner
from .messages import STORE_HOME
from .stores.couponsites import CouponSites
from .stores import STORE_LABELS, Amazon, BTech, Dream2000, Vodafone, AlSheikh, Mobilaty, TwoB, Orange, Raya, Tradeline, Kimo, Xprs, Jumia, Noon, Phones7, Product, StoreBlocked, StoreUnavailable

log = logging.getLogger(__name__)
URL_RE = re.compile(r"https?://\S+")
DROP_CHOICES = [10, 15, 20, 30, 40, 50]


# the stores whose 0% installment plans the bot knows (the others sell cash only, as far as it can tell)
INSTALLMENT_STORES = ("orange", "vodafone", "mobilaty", "twob", "dream2000")

def bold_only(text: str | None) -> str:
    """A saved alert reason ('سعره نزل <b>36%</b>'): escaped, but its own <b> bold kept."""
    return html.escape(text or "").replace("&lt;b&gt;", "<b>").replace("&lt;/b&gt;", "</b>")


class PriceBot:
    in_worker = False        # True in the crawl process (worker.py): it queues messages, the bot sends them

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.db = DB(cfg.db_path)
        self.http = httpx.AsyncClient(http2=False)
        self.stores = {
            "amazon": Amazon(self.http, cfg.amazon_tag or None),
            "jumia": Jumia(self.http, cfg.bot_contact),
            "noon": Noon(self.http, cfg.bot_contact),
            "phones7": Phones7(self.http, cfg.bot_contact),
            "btech": BTech(self.http, cfg.bot_contact),
            "dream2000": Dream2000(self.http, cfg.bot_contact),
            "vodafone": Vodafone(self.http, cfg.bot_contact),
            "alsheikh": AlSheikh(self.http, cfg.bot_contact),
            "mobilaty": Mobilaty(self.http, cfg.bot_contact),
            "orange": Orange(self.http, cfg.bot_contact),
            "twob": TwoB(self.http, cfg.bot_contact),
            "raya": Raya(self.http, cfg.bot_contact),
            "tradeline": Tradeline(self.http, cfg.bot_contact),
            "kimo": Kimo(self.http, cfg.bot_contact),
            "xprs": Xprs(self.http, cfg.bot_contact),
            "couponsites": CouponSites(self.http, cfg.bot_contact),
        }
        app = Application.builder().token(cfg.bot_token).request(SteadyRequest()).post_init(self._set_menu)
        if os.getenv("TELEGRAM_API"):            # another address for Telegram's API (the tests' stand-in)
            app = app.base_url(os.environ["TELEGRAM_API"].rstrip("/") + "/bot")
        self.app = app.build()
        self.scanner = Scanner(cfg, self.db, self.stores, self.send_deal)
        self.scanner.keyword_notify = self.send_keyword_alert
        self.scanner.budget_notify = self.send_budget_alert
        self.scanner.monthly_notify = self.send_monthly_alert
        self.scanner.model_notify = self.send_model_alert
        self._queries: dict[str, str] = {}   # short id -> search text, for the "watch this" button
        self._register()

    # ---------- sending ----------
    def deal_keyboard(self, p: Product, hot: bool = False) -> Kb:
        url = self.stores[p.store].affiliate_url(p)
        return Kb([
            [Btn(f"{'🔥 افتح العرض' if hot else '🛒 افتح'} على {STORE_LABELS.get(p.store, p.store)}", url=url)],
            [Btn("🎯 تابع المنتج", callback_data=f"tw:{p.key}"),
             Btn("📈 تاريخ السعر", callback_data=f"hist:{p.key}")],
        ])

    def channel_keyboard(self, p: Product, hot: bool = False) -> Kb:
        """Under a post in the public channel, where nobody can write: every button leads somewhere they can search."""
        bot = f"https://t.me/{os.getenv('BOT_USERNAME') or 'MobileDealsEG_bot'}?start="
        rows = [[Btn(f"{'🔥 افتح العرض' if hot else '🛒 افتح'} على {STORE_LABELS.get(p.store, p.store)}",
                     url=self.stores[p.store].affiliate_url(p))]]
        row = self.db.product(p.key)
        if p.category == "mobiles" and row is not None and row["model_key"]:
            rows.append([Btn("🔔 نبهني لو نزل تاني", url=f"{bot}m_{self.db.model_id(row['model_key'])}")])
        more = [Btn("🔎 دوّر على منتج", url=bot + "search")]
        if self.cfg.webapp_url:
            from . import webpublish
            more.append(Btn("📱 الأسعار والتقسيط", url=webpublish.link(self.cfg.webapp_url, src=self.cfg.webapp_dir)))
        return Kb([*rows, more])

    @staticmethod
    def is_night(now=None) -> bool:
        from datetime import datetime
        return (now or datetime.now(ZoneInfo("Africa/Cairo"))).hour < 8

    SNIPE_DROP = 40           # a real drop this big is sent even at night (silently): it may be gone by morning

    @classmethod
    def snipe(cls, d: DealInfo) -> bool:
        return d.has_history and not d.fake_discount and max(d.drop_vs_avg, d.drop_vs_prev) >= cls.SNIPE_DROP

    async def send_deal(self, chat_id, p: Product, d: DealInfo, reason: str = "") -> None:
        if isinstance(chat_id, int) and chat_id > 0 and self.is_night():
            u = self.db.con.execute("SELECT night FROM users WHERE chat_id=?", (chat_id,)).fetchone()
            if u is not None and (u["night"] is None or u["night"]):
                if not self.snipe(d):
                    self.db.hold(chat_id, p.key, p.best_price, reason)    # sent with the morning summary
                    return
                # a really big real drop sells out before morning: sent now, without a sound
                row = self.db.con.execute("SELECT key, model_key FROM products WHERE key=?", (p.key,)).fetchone()
                verdict = self.db.price_verdict(self.db.model_keys(row), p.price) if row else None
                text = "⚡ <b>عرض قوي ممكن يخلص قبل الصبح</b>، فبعتناهولك دلوقتي من غير صوت\n\n" + deal_text(p, d, reason, verdict)
                await self.deliver(chat_id, text, self.deal_keyboard(p), p.image if len(text) <= 1000 else None,
                                   paced=False, silent=True)
                return
        row = self.db.con.execute("SELECT key, model_key FROM products WHERE key=?", (p.key,)).fetchone()
        verdict = self.db.price_verdict(self.db.model_keys(row), p.price) if row else None
        hot = reason.startswith(Scanner.HOT)
        text = hot_text(p, d, reason) if hot else deal_text(p, d, reason, verdict)
        to = getattr(getattr(self, "cfg", None), "channel_id", "")
        channel = bool(to) and str(chat_id) == str(to)
        await self.deliver(chat_id, text, self.channel_keyboard(p, hot) if channel else self.deal_keyboard(p, hot),
                           photo=p.image if len(text) <= 1000 else None, silent=channel and self.is_night(),
                           prio=(1000 if hot else 0) + (self.scanner.worth(p, d) if getattr(self, "scanner", None)
                                                        else Scanner.saving_pct(p, d)))        # a hot one goes out first

    # ---------- alerts go out one at a time: a minute or two apart, never ten at once ----------
    PACE = (60, 120)          # seconds between two alerts to the same chat (random, so it feels natural)

    async def deliver(self, chat_id, text: str, kb: Kb | None = None, photo: str | None = None,
                      paced: bool = True, prio: float = 0, silent: bool = False) -> None:
        """An alert nobody asked for right now. Kept in the outbox (it survives a restart) and sent when this
        chat's turn comes; paced=False sends at once (an answer to something the user just did). The crawl process
        only queues: the bot looks into the outbox every few seconds."""
        apart = getattr(self, "in_worker", False)
        if not paced and not apart:
            await self._send_now(chat_id, text, kb, photo, **({"silent": True} if silent else {}))
            return
        if not self.db.outbox_add(chat_id, text, kb.to_json() if kb else None, photo,
                                  prio=prio if paced else DB.PRIO_NOW, silent=silent):
            log.info("outbox full for %s: alert dropped", chat_id)
        if not apart:
            await self.drain_outbox()

    async def _send_now(self, chat_id, text: str, kb: Kb | None, photo: str | None, silent: bool = False) -> None:
        if photo:
            try:
                await self.app.bot.send_photo(chat_id, photo, caption=text, parse_mode=ParseMode.HTML, reply_markup=kb,
                                              disable_notification=silent)
                return
            except Exception as e:  # bad image URL etc. -> plain text
                log.info("photo failed, sending text: %s", e)
        await self.app.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, reply_markup=kb,
                                        disable_web_page_preview=True, disable_notification=silent)

    async def drain_outbox(self, c=None) -> int:
        """Every chat whose pause is over gets its oldest waiting alert. Runs every 15 s and after each new alert."""
        if getattr(self, "_draining", False):
            return 0
        self._draining = True
        sent = 0
        try:
            nxt = self.__dict__.setdefault("_next_alert_at", {})
            for chat, urgent in self.db.outbox_chats().items():
                if time.time() < nxt.get(chat, 0) and urgent < DB.PRIO_NOW:
                    continue
                while (row := self.db.outbox_pop(chat)) is not None:
                    to = int(chat) if chat.lstrip("-").isdigit() else chat
                    kb = Kb.de_json(json.loads(row["kb"]), self.app.bot) if row["kb"] else None
                    try:
                        await self._send_now(to, row["text"], kb, row["photo"], **({"silent": True} if row["silent"] else {}))
                        sent += 1
                    except Exception as e:
                        from telegram.error import Forbidden
                        if isinstance(e, Forbidden):       # blocked the bot: nothing more for this chat
                            self.db.outbox_clear(chat)
                        log.info("alert to %s failed: %s", chat, e)
                    if (row["prio"] or 0) < DB.PRIO_NOW:       # one deal, then a pause; a summary goes out whole
                        nxt[chat] = time.time() + random.uniform(*self.PACE)
                        break
                    if self.db.outbox_chats().get(chat, 0) < DB.PRIO_NOW:
                        break
        finally:
            self._draining = False
        return sent

    # ---------- commands ----------
    def _register(self) -> None:
        a = self.app
        a.add_handler(CommandHandler(["start", "help"], self.cmd_start))
        a.add_handler(CommandHandler("track", self.cmd_track))
        a.add_handler(CommandHandler("top", self.cmd_top))
        a.add_handler(CommandHandler("week", self.cmd_week))
        a.add_handler(CommandHandler("drops", self.cmd_drops))
        a.add_handler(CommandHandler("upgrade", self.cmd_upgrade))
        a.add_handler(CommandHandler("new", self.cmd_new))
        a.add_handler(CommandHandler("night", self.cmd_night))
        a.add_handler(CommandHandler("bank", self.cmd_bank))
        a.add_handler(CommandHandler("taqseet", self.cmd_taqseet))
        a.add_handler(CommandHandler("index", self.cmd_index))
        a.add_handler(CommandHandler("fake", self.cmd_fake))
        a.add_handler(CommandHandler("rank", self.cmd_rank))
        a.add_handler(CommandHandler("trending", self.cmd_trending))
        a.add_handler(CommandHandler("app", self.cmd_app))
        a.add_handler(CommandHandler("compare", self.cmd_compare))
        a.add_handler(CommandHandler("coupons", self.cmd_coupons))
        a.add_handler(CommandHandler("status", self.cmd_status))
        a.add_handler(CommandHandler("list", self.cmd_list))
        a.add_handler(CommandHandler("stores", self.cmd_stores))
        a.add_handler(CommandHandler("drop", self.cmd_drop))
        a.add_handler(CommandHandler("pause", self.cmd_pause))
        a.add_handler(CommandHandler("resume", self.cmd_resume))
        a.add_handler(CommandHandler(["price", "search", "s"], self.cmd_price))
        a.add_handler(CommandHandler(["watch", "follow"], self.cmd_watch))
        a.add_handler(CommandHandler("scope", self.cmd_scope))
        a.add_handler(CommandHandler("health", self.cmd_health))
        a.add_error_handler(self.on_error)
        a.add_handler(CallbackQueryHandler(self.on_button))
        from telegram.ext import InlineQueryHandler
        a.add_handler(InlineQueryHandler(self.on_inline))
        a.add_handler(MessageHandler(filters.TEXT & filters.Regex(URL_RE) & ~filters.COMMAND, self.on_link))
        a.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.on_text))
        a.add_handler(MessageHandler(filters.COMMAND & filters.ChatType.PRIVATE, self.on_unknown_command))
        jq = a.job_queue
        jq.run_repeating(self.heartbeat, 300, first=5, name="heartbeat")
        jq.run_repeating(self.drain_outbox, 15, first=20, name="outbox",
                         job_kwargs={"max_instances": 1, "coalesce": True})
        jq.run_once(self.first_lists, 10, name="lists")          # /top ready from memory soon after a start
        jq.run_daily(self.morning_digest, dtime(8, 0, tzinfo=ZoneInfo("Africa/Cairo")), name="morning")
        jq.run_daily(self._unless_server(self._apart("digest")), dtime(20, 0, tzinfo=ZoneInfo("Africa/Cairo")), name="daily")
        jq.run_daily(self._unless_server(self._apart("weekly")), dtime(20, 5, tzinfo=ZoneInfo("Africa/Cairo")), days=(5,), name="weekly")
        # the crawl also looks at the watched products once an hour (see worker.py). CRAWL_MINUTES=0: never. A server
        # that just started first gives the laptop time to say it is on
        if self.cfg.crawl_minutes > 0:
            jq.run_repeating(self.crawl_tick, self.cfg.crawl_minutes * 60,
                             first=int(os.getenv("CRAWL_FIRST_S", "400" if os.getenv("RUNNER") == "server" else "15")),
                             name="crawl", job_kwargs={"max_instances": 1, "coalesce": True})

    async def cmd_start(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        user = self.db.ensure_user(u.effective_chat.id)
        arg = (c.args or [""])[0]
        if arg.startswith("m_"):                 # "🔔 نبهني لو نزل" from the Mini App ("m_<id>_10": only at a 10% drop)
            mid, _, pct = arg[2:].partition("_")
            await self.watch_model(u.effective_chat.id, mid, int(pct) if pct in ("5", "10", "15") else None)
            return
        if arg == "search":                      # "🔎 دوّر على منتج" under a post in the channel
            await u.message.reply_text("🔎 اكتب اسم أي منتج وهقولك أرخص سعر فين.\nمثلًا: <code>Samsung A57</code> أو <code>غسالة توشيبا</code>",
                                       parse_mode=ParseMode.HTML)
            return
        await u.message.reply_text(HELP, parse_mode=ParseMode.HTML,
                                   reply_markup=Kb([[Btn("📋 كل الأوامر", callback_data="help:all")]]))
        await self.scanner.send_coupon_digests(self.send_coupons, users=[user])

    async def _track(self, u: Update, url: str, target: float | None) -> None:
        chat = u.effective_chat.id
        self.db.ensure_user(chat)
        store = self.scanner.store_for_url(url)
        if store is None:
            await u.message.reply_text("اللينك ده مش من المتاجر اللي البوت بيتابعها (أمازون، نون، جوميا، بي تك، فودافون، أورنج، الشيخ، دريم 2000، موبايلاتي، 2B، راية، تريد لاين، كيمو، XPRS) 🤔")
            return
        wait = await u.message.reply_text("⏳ بجيب السعر...")
        try:
            p, d = await self.scanner.check_product(url)
        except StoreUnavailable:
            await wait.edit_text(f"{store.label} لسه مش متوصّل بالبوت. جوميا وأمازون شغالين.")
            return
        except StoreBlocked:
            await wait.edit_text("المنتج ده لسه مش متسجل عندي، وأنا شغال دلوقتي من سيرفر احتياطي مش بيفتح صفحات المتاجر. "
                                 "ابعت اللينك تاني كمان شوية 🙏" if self.scanner.offline else
                                 f"{store.label} موقف الطلبات شوية، جرب كمان ساعة.")
            return
        except Exception as e:
            log.warning("track failed: %s", e)
            await wait.edit_text("حصلت مشكلة وأنا بجيب السعر، جرب تاني كمان شوية.")
            return
        if p is None:
            await wait.edit_text("مش لاقي سعر للمنتج ده (ممكن يكون خلصان من المخزن).")
            return
        if not p.in_stock:
            self.db.add_watch(chat, p.key, target)
            self.db.meta_set(f"oos:{p.key}", "1")
            msg = [f"😕 <b>{html.escape(short_title(p.title, 150))}</b>",
                   f"خلصان دلوقتي على {store.label}" + (f" (سعره هناك {egp(p.price)})" if p.price else ""),
                   "🔔 هتابعهولك وأول ما يرجع متاح هبعتلك على طول."]
            row = self.db.product(p.key)
            others = []
            for k in (self.db.model_keys(row) if row is not None else []):
                o = self.db.product(k)
                if o is not None and o["key"] != p.key and o["last_seen"] >= time.time() - 2 * 86400:
                    others.append(o)
            if others:
                msg.append("\n🛒 <b>نفس الموديل متاح دلوقتي في:</b>")
                seen = set()
                for o in sorted(others, key=lambda o: o["last_price"]):
                    if o["store"] in seen:
                        continue
                    seen.add(o["store"])
                    msg.append(f'  • <a href="{html.escape(shop(o))}">{STORE_LABELS.get(o["store"], o["store"])}</a>: '
                               f'<b>{egp(o["last_price"])}</b>')
                    if len(seen) >= 4:
                        break
            await wait.edit_text("\n".join(msg), parse_mode=ParseMode.HTML, disable_web_page_preview=True)
            return
        self.db.add_watch(chat, p.key, target)
        rows = self.db.history(p.key, 0)
        msg = [f"✅ بتابع: <b>{html.escape(short_title(p.title, 150))}</b>",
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
        if self._from_own_search(u):
            return
        await self._track(u, URL_RE.search(u.message.text).group(0), None)

    async def _set_menu(self, app) -> None:
        from telegram import BotCommand
        await app.bot.set_my_commands([
            BotCommand("top", "أحسن العروض دلوقتي (اكتب بعدها قسم: لابتوب، تلفزيونات...)"),
            BotCommand("price", "اعرف سعر أي حاجة (أو اكتب اسمها على طول)"),
            BotCommand("drops", "موبايلات سعرها نزل النهارده بجد (نفس المتجر عن امبارح)"),
            BotCommand("upgrade", "الجيل الجديد بنفس سعر القديم: متشتريش القديم"),
            BotCommand("week", "ملخص الأسبوع: أكبر تخفيضات حقيقية واللي غلي"),
            BotCommand("new", "موبايلات جديدة نزلت السوق"),
            BotCommand("night", "التنبيهات بالليل: تستنى للصبح ولا فورًا"),
            BotCommand("app", "افتح تطبيق الأسعار: كل الموبايلات والتقسيط والسوق"),
            BotCommand("trending", "الناس بتدور على إيه الأسبوع ده، وأرخص سعر لكل حاجة"),
            BotCommand("rank", "مين أرخص متجر موبايلات: ترتيب المتاجر"),
            BotCommand("fake", "خصومات وهمية: خصم كبير ونفس الموبايل أرخص في متجر تاني"),
            BotCommand("index", "مؤشر أسعار الموبايلات: غليت ولا رخصت، وحسب الماركة"),
            BotCommand("taqseet", "خريطة التقسيط: أقوى موبايل بكل مبلغ في الشهر بدون فوايد"),
            BotCommand("bank", "بنكك: عشان أقولك تقسط بكارتك لحد كام شهر بدون فوايد"),
            BotCommand("compare", "قارن حاجتين: /compare S26 FE و A57"),
            BotCommand("watch", "تابعلي منتج: /watch ثلاجة توشيبا 15000"),
            BotCommand("list", "اللي بتتابعه"),
            BotCommand("coupons", "أكواد الخصم الشغالة"),
            BotCommand("scope", "تنبيهات لكل المنتجات ولا الموبايلات بس"),
            BotCommand("drop", "أقل نسبة نزول تستاهل تنبيه"),
            BotCommand("stores", "اختار المتاجر"),
            BotCommand("status", "حالة البوت"),
            BotCommand("pause", "وقف التنبيهات"),
            BotCommand("resume", "شغّل التنبيهات"),
        ])
        await self.set_app_button(app.bot)

    async def set_app_button(self, bot) -> None:
        """The button next to the message box opens the Mini App, so nobody has to know about /app."""
        from telegram import MenuButtonCommands, MenuButtonWebApp
        url = self.cfg.webapp_url
        try:
            if url.startswith("https://"):
                from . import webpublish
                await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
                    "📱 الأسعار", WebAppInfo(url=webpublish.link(url, src=self.cfg.webapp_dir))))
            else:
                await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
        except Exception as e:
            log.info("menu button not set: %s", e)

    # ---------- @bot search from any chat ----------
    async def on_inline(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        """'@MobileDealsEG_bot S26 FE' in any chat: the cheapest offers, one tap to send one."""
        from .webexport import display_name
        from telegram import InlineQueryResultArticle, InputTextMessageContent
        q = u.inline_query
        words = (q.query or "").strip()
        if len(words) < 2:
            await q.answer([], cache_time=5, is_personal=False)
            return
        rows = [r for r in self.db.search(words) if r["last_price"]][:40]
        if not rows:
            fixed = self.db.corrected(words)
            if fixed:
                rows = self.db.search(fixed)[:40]
        results, seen = [], set()
        for r in sorted(rows, key=lambda r: r["last_price"]):
            label = STORE_LABELS.get(r["store"], r["store"])
            ident = (r["store"], r["model_key"] or r["title"][:45], r["last_price"])
            if ident in seen:
                continue
            seen.add(ident)
            tax = {"unpaid": " · 🧾❌ مش مدفوع الضريبة"}.get(r["tax"] or "", "")
            market = self.db.model_market(r["model_key"]) if r["model_key"] else None
            where = ""
            if market and market["stores"] > 1:
                where = ("✅ أرخص سعر في " if r["last_price"] <= market["low"] else
                         f"⚠️ في أرخص منه بـ {egp(market['low'])}، من ") + \
                        f"{stores_word(market['stores'])} (أغلاهم {egp(market['high'])})\n"
            text = (f'🛒 <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 150))}</a>\n'
                    f"💰 <b>{egp(r['last_price'])}</b> في {label}{tax}{seen_ago(r)}\n{where}"
                    f"🤖 من @{(self.app.bot.username or 'MobileDealsEG_bot')}")
            kb = None
            if self.cfg.webapp_url:
                from . import webpublish
                # the model key's words ("samsung a57 256") find it in the app; a store's long title would not
                find = " ".join(w for w in (r["model_key"] or "").split("|")[1:3] if w and w != "0") or words
                kb = Kb([[Btn("📱 كل الأسعار", url=webpublish.link(self.cfg.webapp_url, find))]])
            results.append(InlineQueryResultArticle(
                id=str(len(results)), title=f"{egp(r['last_price'])} · {label}"
                + (" · ✅ الأرخص" if market and market["stores"] > 1 and r["last_price"] <= market["low"] else ""),
                description=(display_name(r["model_key"], [r["title"]]) if r["model_key"] else None)
                or short_title(r["title"], 100), thumbnail_url=r["image"] or None, reply_markup=kb,
                input_message_content=InputTextMessageContent(text, parse_mode=ParseMode.HTML)))
            if len(results) >= 10:
                break
        await q.answer(results, cache_time=300, is_personal=False)

    # ---------- price history ----------
    async def send_history(self, chat: int, key: str) -> None:
        """The same model on every store: a chart once there is real history, and the numbers in words."""
        from datetime import datetime
        from .chart import draw
        prod = self.db.product(key)
        if prod is None:
            await self.app.bot.send_message(chat, "المنتج ده مش موجود عندي دلوقتي 🤔")
            return
        cheapest: dict[str, tuple[float, str]] = {}      # per store, its cheapest listing of this model
        for k in self.db.model_keys(prod):
            other = self.db.product(k)
            if other is not None and (other["store"] not in cheapest or other["last_price"] < cheapest[other["store"]][0]):
                cheapest[other["store"]] = (other["last_price"], k)
        if not cheapest:
            cheapest[prod["store"]] = (prod["last_price"], key)
        series: dict[str, list[tuple[int, float]]] = {}
        for store, (_, k) in cheapest.items():
            pts = [(r["ts"], r["price"]) for r in self.db.history(k, 0)]
            if pts:
                series[STORE_LABELS.get(store, store)] = pts
        allpts = [(t, p, s) for s, pts in series.items() for t, p in pts]
        lines = [f"📈 <b>تاريخ السعر</b> — {html.escape(short_title(prod['title'], 110))}", ""]
        now_rows = sorted(cheapest.items(), key=lambda kv: kv[1][0])
        lines.append("🏪 <b>الأسعار دلوقتي:</b>")
        from . import installments
        for n, (store, (price, k)) in enumerate(now_rows):
            mark = "👈 الأرخص" if n == 0 and len(now_rows) > 1 else ""
            row = self.db.product(k)
            plan = self.db.installment(row) if row is not None else None
            inst = f" · {installments.line(plan, price, short=True)}" if plan else ""
            lines.append(f"  • {STORE_LABELS.get(store, store)}: <b>{egp(price)}</b>{inst} {mark}".rstrip())
        if allpts:
            low = min(allpts, key=lambda x: x[1])
            high = max(allpts, key=lambda x: x[1])
            day = lambda t: datetime.fromtimestamp(t, ZoneInfo("Africa/Cairo")).strftime("%d/%m")
            span = (max(t for t, _, _ in allpts) - min(t for t, _, _ in allpts)) / 86400
            lines += ["", f"📉 أقل سعر اتسجل: <b>{egp(low[1])}</b> في {low[2]} ({day(low[0])})",
                      f"📈 أعلى سعر اتسجل: {egp(high[1])} في {high[2]} ({day(high[0])})",
                      f"🕒 بنتابعه من {count(span, 'd')}" if span >= 1 else f"🕒 بنتابعه من {count(max(1, span * 24), 'h')}"]
            lines[-1] += f" ({len(allpts)} قراءة)"
        verdict = self.db.price_verdict(self.db.model_keys(prod), prod["last_price"])
        if verdict:
            lines += ["", verdict]
        # a chart only when there is something to see: a day of readings with at least one price change
        span_s = (max(t for t, _, _ in allpts) - min(t for t, _, _ in allpts)) if allpts else 0
        moved = any(len({p for _, p in pts}) > 1 for pts in series.values())
        png = await draw("price", series) if span_s >= 86400 and (moved or len(series) > 1) and len(allpts) >= 3 else None
        if png is None:
            lines += ["", "ℹ️ لسه بنجمع تاريخ للموديل ده، الرسم البياني هيظهر لما يبقى فيه يوم كامل من الأسعار."]
        text = "\n".join(lines)
        if png and len(text) <= 1000:
            try:
                await self.app.bot.send_photo(chat, png, caption=text, parse_mode=ParseMode.HTML)
                return
            except Exception as e:
                log.info("chart photo failed, sending text: %s", e)
        await self.app.bot.send_message(chat, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    # ---------- owner ----------
    async def tell_owner(self, messages: list[str]) -> None:
        from .health import owner_chat
        owner = owner_chat()
        if not owner or not messages:
            return
        for text in messages:
            try:
                await self.deliver(owner, text, paced=False)
            except Exception:
                log.exception("owner message failed")

    async def cmd_health(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        from .health import report
        from .stores import STORE_LABELS
        await u.message.reply_text(report(self.db, {n: STORE_LABELS.get(n, s.label) for n, s in self.stores.items()}),
                                   parse_mode=ParseMode.HTML)

    AGAIN = (20, 60, 180)     # seconds after which a question whose answer couldn't be sent is answered again

    def _answer_later(self, update: object) -> None:
        """The connection was down when the answer was ready: work it out again a bit later. Only plain questions (a
        price, a search): a command or a button may have done its job already."""
        text = update.message.text if isinstance(update, Update) and update.message else None
        if not text or text.startswith("/"):
            return
        tries = self.__dict__.setdefault("_again", {})
        n = tries.get(update.update_id, 0)
        if n >= len(self.AGAIN):
            return
        tries[update.update_id] = n + 1

        async def later() -> None:
            await asyncio.sleep(self.AGAIN[n])
            await self.app.process_update(update)
            if tries.get(update.update_id) == n + 1:          # it went out
                tries.pop(update.update_id, None)
        task = asyncio.create_task(later())
        waiting = self.__dict__.setdefault("_waiting_answers", set())
        waiting.add(task)                                     # held, or Python may drop it half way
        task.add_done_callback(waiting.discard)

    async def on_error(self, update: object, c: ContextTypes.DEFAULT_TYPE) -> None:
        """Anything that went wrong while answering someone: log it, and tell the owner (once an hour at most)."""
        from telegram.error import Conflict, NetworkError, TimedOut
        err = c.error
        if isinstance(err, (NetworkError, TimedOut, Conflict)):
            log.info("telegram: %s", err)
            if not isinstance(err, Conflict):
                self._answer_later(update)
            return
        log.error("error while handling an update", exc_info=err)
        if time.time() - getattr(self, "_owner_error_at", 0) > 3600:
            self._owner_error_at = time.time()
            await self.tell_owner([f"🐞 حصل خطأ وأنا برد على رسالة: <code>{html.escape(type(err).__name__)}: "
                                   f"{html.escape(str(err)[:200])}</code>\nالتفاصيل في bot.log"])

    # ---------- jobs ----------
    def _apart(self, kind: str):
        """A job that runs in a process of its own (worker.py)."""
        async def run(c) -> None:
            from . import worker
            code = await worker.start(self, kind)
            if code:
                log.warning("worker: %s ended with %s", kind, code)
        return run

    async def first_lists(self, c=None) -> None:
        """/top and /week from the last crawl's lists; worked out now when there are none (a first start) or they are
        old (the laptop was off since yesterday)."""
        from . import worker
        self.db.names()                                      # read the names into memory (in a thread of its own)
        await asyncio.to_thread(worker.load_lists, self)
        made = max((at for at, *_ in self.scanner.__dict__.get("_top_cache", {}).values()), default=0)
        if time.time() - made > 2 * 3600:
            await self.make_lists()

    async def make_lists(self) -> None:
        """Work the lists out beside the bot, then answer from them."""
        from . import worker
        await self._apart("lists")(None)
        await asyncio.to_thread(worker.load_lists, self)

    async def missed_summaries(self, now=None) -> list[str]:
        """The evening summary and the Friday report, when the bot was restarting at their minute (looked at every
        few minutes after it). Each goes out once a day, whichever copy sends it (the day is shared)."""
        from datetime import datetime
        now = now or datetime.now(ZoneInfo("Africa/Cairo"))
        if now.hour < 20 or (now.hour == 20 and now.minute < 15) or getattr(self, "_catching_up", False):
            return []
        self._catching_up, ran = True, []
        try:
            if self.db.meta_get("digest_day") != now.strftime("%Y-%m-%d"):
                await self._apart("digest")(None)
                ran.append("digest")
            if now.weekday() == 4 and self.db.meta_get("weekly_week") != now.strftime("%G-W%V"):
                await self._apart("weekly")(None)
                ran.append("weekly")
        finally:
            self._catching_up = False
        return ran

    may_crawl = None        # set on a server: () -> why not to crawl now, or None

    async def crawl_tick(self, c=None) -> int | None:
        """One crawl, beside the bot instead of inside it: nobody waits for an answer while prices are saved."""
        from . import worker
        why = self.may_crawl() if self.may_crawl else None
        if why:
            log.info("no crawl now: %s", why)
            return None
        code = await worker.start(self, "crawl", *(["--quiet"] if self.scanner.quiet else []))
        if code == 0:
            await asyncio.to_thread(worker.load_lists, self)
            self.load_last_run()
        elif code != worker.BUSY:
            log.warning("worker: the crawl ended with %s", code)
        await self.drain_outbox()
        return code

    def load_last_run(self) -> None:
        try:
            self.scanner.last_run = json.loads(self.db.meta_get("last_run", "") or "{}") or self.scanner.last_run
        except ValueError:
            pass

    @staticmethod
    def _unless_server(job):
        """The evening summary comes from one copy only: the always-on server when there is one."""
        async def run(c) -> None:
            from . import handoff
            if not handoff.SERVER_ON:
                await job(c)
        return run

    async def heartbeat(self, c) -> None:
        """Tell the GitHub Actions copy we are on, so it stays quiet (needs GH_TOKEN + GH_REPO), and the servers: what
        people changed since the last time goes both ways with it (a few KB)."""
        from . import handoff, servers
        if os.getenv("RUNNER", "laptop") == "laptop" and servers.listed():
            await servers.exchange_all(self.db, "laptop", rows=False)
        await handoff.keep_cloud_chain()          # a cloud copy always waiting to take over
        token, repo = os.getenv("GH_TOKEN", ""), os.getenv("GH_REPO", "")
        if not (token and repo):
            return
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        api = f"https://api.github.com/repos/{repo}/actions/variables"
        names = ["LAPTOP_SEEN"]
        try:
            if os.getenv("RUNNER") == "server":
                # the laptop reads every store, so while it is on it sends the alerts (never both: people would get
                # each one twice). While it is off the server writes its heartbeat too: the cloud runs stay quiet
                r = await self.http.get(f"{api}/LAPTOP_SEEN", headers=headers, timeout=30)
                seen = float(r.json().get("value") or 0) if r.status_code == 200 else 0.0
                laptop = seen != self.__dict__.get("_wrote_seen") and time.time() - seen < 15 * 60
                self.scanner.quiet = laptop
                names = ["SERVER_SEEN"] if laptop else ["SERVER_SEEN", "LAPTOP_SEEN"]
            for name in names:
                body = {"name": name, "value": str(int(time.time()))}
                r = await self.http.patch(f"{api}/{name}", headers=headers, json=body, timeout=30)
                if r.status_code == 404:   # variable not created yet
                    r = await self.http.post(api, headers=headers, json=body, timeout=30)
                if name == "LAPTOP_SEEN":
                    self._wrote_seen = float(body["value"])
                if r.status_code >= 400:
                    log.warning("heartbeat: GitHub said %s for %s", r.status_code, name)
        except Exception as e:
            log.info("heartbeat failed: %s", e)

    async def sync_job(self) -> None:
        """Exchange news with the servers; then merge what the cloud copy saved, and save ours (laptop side)."""
        import asyncio
        from . import servers, sync
        who = os.getenv("RUNNER", "laptop")
        served = await servers.exchange_all(self.db, who) if who in ("laptop", "cloud") else 0
        if not sync.enabled() or who == "cloud":
            return
        try:
            merged_at = float(self.db.meta_get("merged_remote_at", "0") or 0)
            sync.apply(self.db, await asyncio.to_thread(sync.fetch, merged_at))
            if sync.push_due(self.db, served > 0):
                snap, at = await asyncio.to_thread(sync.snapshot, self.db)   # never on the main thread
                if await asyncio.to_thread(sync.upload, snap, at, os.getenv("RUNNER", "laptop")):
                    sync.mark_pushed(self.db, at)
        except Exception:
            log.exception("sync failed")

    WEEK_TTL = 90 * 60

    def week_changes(self, stores: str, fresh: bool = False) -> dict:
        """The week's changes for a set of stores, remembered until the next crawl (they only change then)."""
        cache = self.__dict__.setdefault("_week_cache", {})
        hit = cache.get(stores)
        if hit and not fresh and time.time() - hit[0] < self.WEEK_TTL:
            return hit[1]
        ch = self.db.weekly_changes(7, stores.split(","))
        cache[stores] = (time.time(), ch)
        return ch

    def _warm_all(self) -> int:
        n = self.scanner.warm_top()
        for stores in {u["stores"] for u in self.db.users()} | set(self.__dict__.get("_week_cache", {})):
            self.week_changes(stores, fresh=True)        # /week for every store choice people have
            n += 1
        try:
            self.phone_texts(fresh=True)                 # /drops and /upgrade
            n += 1
        except Exception:
            log.exception("the /drops and /upgrade answers failed")
        return n

    def phone_texts(self, fresh: bool = False) -> dict:
        """The answers of /drops and /upgrade, remembered like /week: {name: (when, text)}."""
        cache = self.__dict__.setdefault("_texts", {})
        if fresh or "drops" not in cache or time.time() - cache["drops"][0] > self.WEEK_TTL:
            from . import webexport
            from .messages import drops_digest_text, upgrade_text
            models, at = webexport.build(self.db)["models"], time.time()
            cache["drops"] = (at, drops_digest_text(webexport.todays_drops(models), limit=12) or "")
            cache["upgrade"] = (at, upgrade_text(webexport.upgrade_pairs(models)))
        return cache

    async def warm_top(self, c=None) -> None:
        """/top and /week answer from memory: work them out now, in a worker thread, not when someone asks."""
        try:
            t = time.time()
            n = await asyncio.to_thread(self._warm_all)
            log.info("top lists ready (%d) in %.0f s", n, time.time() - t)
        except Exception:
            log.exception("warming /top failed")

    async def publish_webapp(self) -> None:
        """Put the Mini App's fresh prices online (gh-pages), at most once an hour, from the laptop."""
        import asyncio
        from . import webpublish
        if not webpublish.enabled() or not webpublish.due(self.db):   # laptop or cloud: whoever crawled
            return
        try:
            if await asyncio.to_thread(webpublish.publish, self.cfg.webapp_dir):
                webpublish.mark(self.db)
                log.info("webapp published")
                v = webpublish.version(self.cfg.webapp_dir)
                if self.db.meta_get("webapp_version") != v:      # a new page: the menu button points at it
                    await self.set_app_button(self.app.bot)
                    self.db.meta_set("webapp_version", v)
        except Exception:
            log.exception("webapp publish failed")

    async def crawl_job(self, c) -> None:
        await self.sync_job()               # pick up what the cloud did while the laptop was off
        await self.scanner.crawl_all()
        await self.warm_top()
        await self.publish_webapp()
        await self.tell_owner(self.scanner.health_messages)
        if self.scanner.new_codes:
            for u in self.db.users():
                mine = [c for c in self.scanner.new_codes if c["store"] in u["stores"].split(",")]
                if mine:
                    try:
                        await self.deliver(u["chat_id"], codes_text(mine, "🆕🎟️ <b>كود خصم جديد ظهر!</b>"), prio=50)
                    except Exception:
                        log.exception("code alert failed")
        await self.scanner.send_coupon_digests(lambda *a: self.send_coupons(*a, paced=True))
        await self.announce_launches(getattr(self.scanner, "new_launches", []))
        await self.sync_job()

    async def announce_launches(self, launches: list[dict]) -> int:
        """🆕 a phone model that just reached the market (seen in 2+ stores), to everyone who follows phones."""
        sent = 0
        for m in launches:
            r = m["row"]
            for u in self.db.users():
                mine = [s for s in m["stores"] if s in u["stores"].split(",")]
                if u["paused"] or not mine:
                    continue
                text = (f"🆕 <b>موبايل جديد نزل السوق</b>\n\n📱 {html.escape(short_title(r['title'], 120))}\n"
                        f"💰 من <b>{r['last_price']:,.0f} ج.م</b> في {STORE_LABELS.get(r['store'], r['store'])}\n"
                        f"🏪 موجود في {stores_word(len(m['stores']))}: "
                        + "، ".join(STORE_LABELS.get(s, s) for s in m["stores"]))
                kb = Kb([[Btn("🛒 افتحه", url=shop(r))],
                         [Btn("🎯 تابع سعره", callback_data=f"tw:{r['key']}"),
                          Btn("📈 الأسعار", callback_data=f"hist:{r['key']}")]])
                try:
                    await self.deliver(u["chat_id"], text, kb, prio=40)
                    sent += 1
                except Exception:
                    log.exception("launch alert failed for %s", u["chat_id"])
        return sent

    async def morning_digest(self, c=None) -> int:
        """☀️ the alerts held overnight, in one message, each with its price now (and a note if the deal ended)."""
        sent = 0
        for chat, rows in self.db.take_held().items():
            seen, lines = set(), []
            for r in rows:
                if r["key"] in seen:
                    continue
                seen.add(r["key"])
                now_p = r["coupon_price"] or r["last_price"]
                ended = now_p > r["held_price"] * 1.03
                lines.append(f'{len(lines) + 1}. <a href="{html.escape(shop(r))}">{html.escape(short_title(r["title"], 70))}</a>\n'
                             f'    {bold_only(r["reason"])}\n'
                             f'    💰 <b>{now_p:,.0f} ج.م</b> في {STORE_LABELS.get(r["store"], r["store"])}'
                             + (f" ⚠️ رجع غلي (كان {r['held_price']:,.0f})" if ended else ""))
                if len(lines) >= 12:
                    break
            if not lines:
                continue
            more = len({r["key"] for r in rows}) - len(lines)
            text = ("☀️ <b>صباح الخير! دي العروض اللي ظهرت وانت نايم</b>\n\n" + "\n\n".join(lines)
                    + (f"\n\n… و{more} كمان" if more > 0 else "")
                    + "\n\n🌙 التنبيهات بالليل بتستنى للصبح. عايزها فورًا؟ /night")
            try:
                await self.app.bot.send_message(chat, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
                sent += 1
            except Exception:
                log.exception("morning digest failed for %s", chat)
        return sent

    def night_kb(self, chat: int) -> Kb:
        on = self.db.ensure_user(chat)["night"]
        on = 1 if on is None else on
        return Kb([[Btn(("✅ " if on else "") + "🌙 استنى للصبح (من 12 بالليل لـ 8)", callback_data="nt:1")],
                   [Btn(("✅ " if not on else "") + "⚡ ابعت فورًا حتى بالليل", callback_data="nt:0")]])

    def bank_kb(self, chat: int) -> Kb:
        mine = self.db.ensure_user(chat)["bank"]
        rows = [[Btn(("✅ " if mine == b else "") + "🏦 " + b, callback_data=f"bk:{i}")]
                for i, b in enumerate(installments.BANKS)]
        rows.append([Btn(("✅ " if not mine else "") + "مش فارق / معنديش كارت", callback_data="bk:-")])
        return Kb(rows)

    async def cmd_bank(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        await u.message.reply_text(
            "🏦 كارت الائتمان بتاعك من أنهي بنك؟\n"
            "هقولك جنب كل عرض تقسيط بدون فوايد: بكارتك تقسط لحد كام شهر وقسطك كام.",
            reply_markup=self.bank_kb(u.effective_chat.id))

    async def cmd_night(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        await u.message.reply_text("التنبيهات اللي بتظهر بالليل تعمل فيها إيه؟", reply_markup=self.night_kb(u.effective_chat.id))

    async def weekly_report(self, c=None, force_chat: int | None = None) -> int:
        """Friday evening: the week's real drops, rises and cheapest store. Once a week (laptop or cloud)."""
        from datetime import datetime
        from .messages import weekly_text
        week = datetime.now(ZoneInfo("Africa/Cairo")).strftime("%G-W%V")
        if force_chat is None:
            if self.db.meta_get("weekly_week", "") == week:
                return 0
            self.db.meta_set("weekly_week", week)
        sent = 0
        users = self.db.users() if force_chat is None else [self.db.ensure_user(force_chat)]
        from . import market
        import asyncio
        try:                                     # the same for everyone: computed once, off the event loop
            rank, fakes, idx = await asyncio.to_thread(
                lambda: (market.store_ranking(self.db), market.fake_by_store(self.db), market.index(self.db)))
            extra = weekly_market_text(rank, fakes, idx)
        except Exception:
            log.exception("weekly market part failed")
            extra = ""
        for u in users:
            if force_chat is None and u["paused"]:
                continue
            try:
                ch = await asyncio.to_thread(self.week_changes, u["stores"])
                text = weekly_text(ch, phones_only=(u["scope"] or "all") != "all")
                if text and extra:
                    text += "\n\n" + extra
                if text:
                    await self.deliver(u["chat_id"], text, paced=False)
                    sent += 1
                elif force_chat is not None:
                    await self.app.bot.send_message(u["chat_id"], "لسه مفيش تغييرات كفاية الأسبوع ده 📅")
            except Exception:
                log.exception("weekly report failed for %s", u["chat_id"])
        return sent

    def _compare_side(self, words: str, stores: list[str]) -> dict | None:
        rows = [r for r in self.db.search(words) if r["store"] in stores]
        fixed = None
        if not rows:
            fixed = self.db.corrected(words)
            rows = [r for r in self.db.search(fixed) if r["store"] in stores] if fixed else []
        rows = [r for r in rows if r["model_key"] and not r["model_key"].endswith("|0")] or rows
        if not rows:
            return None
        # the model most stores carry among the matches, at its cheapest offer
        count: dict[str, set] = {}
        for r in rows:
            count.setdefault(r["model_key"] or r["key"], set()).add(r["store"])
        from .catalog import normalize_text
        asked = " " + normalize_text(words if not fixed else fixed).replace("برو", "pro").replace("ماكس", "max") \
            .replace("الترا", "ultra").replace("بلس", "plus") + " "

        def extra(k: str) -> int:   # variant words in the model that the question didn't ask for
            name = k.split("|")[1] if "|" in k else ""
            return sum(1 for v in ("promax", "pro", "max", "ultra", "plus", "fe", "lite", "mini", "air", "edge", "xl", "neo")
                       if v in name and v not in asked.replace(" ", "") and not (v in ("pro", "max") and "promax" in name and "promax" in asked.replace(" ", "")))
        model = max(count, key=lambda k: (-extra(k), len(count[k]), -min(r["last_price"] for r in rows if (r["model_key"] or r["key"]) == k)))
        mine = sorted((r for r in rows if (r["model_key"] or r["key"]) == model), key=lambda r: r["last_price"])
        best = mine[0]
        keys = self.db.model_keys(best)
        q = ",".join("?" for _ in keys)
        low30 = self.db.con.execute(f"SELECT MIN(price) FROM prices WHERE key IN ({q}) AND ts>=?",
                                    [*keys, int(time.time()) - 30 * 86400]).fetchone()[0]
        planned = [(r, self.db.installment(r)) for r in mine]
        planned = [(r, p) for r, p in planned if p]
        plan = min(planned, key=lambda x: x[0]["last_price"] / x[1][1]) if planned else None
        return {"words": fixed or words, "row": best, "stores": len(count[model]), "low30": low30, "plan": plan,
                "verdict": self.db.price_verdict(keys, best["last_price"])}

    async def cmd_compare(self, u: Update, c: ContextTypes.DEFAULT_TYPE, text: str | None = None) -> None:
        text = text if text is not None else " ".join(c.args)
        parts = [p.strip() for p in re.split(r"\s+(?:و|ولا|مع|vs\.?|versus|or)\s+|\s*[|،,/]\s*", text, maxsplit=1, flags=re.I) if p.strip()]
        if len(parts) != 2:
            await u.message.reply_text("قارن بين حاجتين كده: <code>/compare S26 FE و A57</code>", parse_mode=ParseMode.HTML)
            return
        user = self.db.ensure_user(u.effective_chat.id)
        sides = [self._compare_side(p, user["stores"].split(",")) for p in parts]
        for p, s in zip(parts, sides):
            if s is None:
                await u.message.reply_text(f"مش لاقي <b>{html.escape(p)}</b> في المتاجر دلوقتي 🤔", parse_mode=ParseMode.HTML)
                return
        if sides[0]["row"]["key"] == sides[1]["row"]["key"]:
            r = sides[0]["row"]
            await u.message.reply_text(
                f"😄 الاتنين طلعوا نفس الحاجة: <b>{html.escape(short_title(r['title'], 80))}</b>\n"
                f"أرخص سعر: <b>{egp(r['last_price'])}</b> في {STORE_LABELS.get(r['store'], r['store'])}\n"
                "اكتب موديلين مختلفين، زي: <code>قارن S26 و A57</code>", parse_mode=ParseMode.HTML)
            return
        lines = ["⚖️ <b>مقارنة</b>", ""]
        for icon, s in zip(("🅰️", "🅱️"), sides):
            r = s["row"]
            tax = {"unpaid": "🧾❌ مش مدفوع الضريبة"}.get(r["tax"] or "", "")
            lines += [f'{icon} <a href="{html.escape(shop(r))}"><b>{html.escape(short_title(r["title"], 80))}</b></a>',
                      f"    💰 أرخص سعر: <b>{egp(r['last_price'])}</b> في {STORE_LABELS.get(r['store'], r['store'])}"
                      f" · في {stores_word(s['stores'])}" + (f" · {tax}" if tax else "")]
            if s["low30"] and s["low30"] < r["last_price"] - 1:
                lines.append(f"    📉 أقل سعر في 30 يوم: {egp(s['low30'])}")
            if s["verdict"]:
                lines.append(f"    {s['verdict']}")
            if s.get("plan"):
                from . import installments
                pr, pp = s["plan"]
                lines.append("    " + installments.line(pp, pr['last_price'], where=STORE_LABELS.get(pr['store'], pr['store']))
                             .replace("\n", "\n    "))
            lines.append("")
        a, b = (s["row"]["last_price"] for s in sides)
        if abs(a - b) < 1:
            lines.append("🟰 نفس السعر تقريبًا")
        else:
            cheap = "🅰️" if a < b else "🅱️"
            lines.append(f"💸 {cheap} أرخص بـ <b>{egp(abs(a - b))}</b> ({abs(a - b) / max(a, b) * 100:.0f}%)")
        taxes = [s["row"]["tax"] == "unpaid" for s in sides]
        if taxes[0] != taxes[1]:
            lines.append(f"⚠️ خلي بالك: {'🅰️' if taxes[0] else '🅱️'} مش مدفوع الضريبة، فسعره مش قصاد سعر الـ "
                         f"{'🅱️' if taxes[0] else '🅰️'} بالظبط (ممكن تحتاج تدفع ضريبته عشان يشتغل على الشبكة)")
        kb = Kb([[Btn("📈 تاريخ 🅰️", callback_data=f"hist:{sides[0]['row']['key']}"),
                  Btn("📈 تاريخ 🅱️", callback_data=f"hist:{sides[1]['row']['key']}")]])
        await u.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=kb,
                                   disable_web_page_preview=True)

    async def cmd_new(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        start = self.db.con.execute("SELECT MIN(first_seen) FROM products").fetchone()[0] or time.time()
        left = 10 - int((time.time() - start) // DAY)
        if left > 0:
            await u.effective_message.reply_text(
                f"🆕 لسه بنتعرف على كل الموبايلات اللي في المتاجر، عشان مانقولش على موبايل قديم إنه جديد.\n"
                f"القايمة دي هتشتغل بعد {count(left, 'd')}، وساعتها هبعتلك أول ما موبايل جديد ينزل في متجرين أو أكتر.")
            return
        launches = self.db.new_models(days=30)[:15]
        if not launches:
            await u.effective_message.reply_text("🆕 مفيش موبايلات جديدة نزلت في آخر 30 يوم.")
            return
        lines = ["🆕 <b>موبايلات نزلت السوق في آخر 30 يوم</b>\n"]
        for m in launches:
            r = m["row"]
            days = int((time.time() - m["first"]) // DAY)
            lines.append(f"📱 <a href=\"{html.escape(shop(r))}\">{html.escape(short_title(r['title'], 70))}</a>\n"
                         f"   من {r['last_price']:,.0f} ج.م · {stores_word(len(m['stores']))} · "
                         + ("النهارده" if days == 0 else f"من {count(days, 'd')}"))
        await u.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML,
                                             disable_web_page_preview=True)

    def app_button(self, query: str, chat_type: str):
        """'📱 قارن في التطبيق': the Mini App opened on this search (web app buttons work in private chats only)."""
        url = self.cfg.webapp_url
        if not url.startswith("https://") or chat_type != "private":
            return None
        from . import webpublish
        return Btn("📱 قارن كل المتاجر في التطبيق", web_app=WebAppInfo(url=webpublish.link(url, query, self.cfg.webapp_dir)))

    async def cmd_app(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        url = self.cfg.webapp_url
        if not url.startswith("https://"):
            await u.message.reply_text("📱 تطبيق الأسعار جاهز بس لسه مش منشور على الإنترنت. لحد ما يتنشر استخدم "
                                       "/taqseet و/index و/rank هنا.")
            return
        q = " ".join(c.args or [])
        from . import webpublish
        link = webpublish.link(url, q, self.cfg.webapp_dir)
        await u.message.reply_text(
            "📱 <b>تطبيق الأسعار</b>\nكل موبايل بأسعاره في كل المتاجر على سطر واحد، وخريطة التقسيط بدون فوايد "
            "على كارتك، ومؤشر السوق.", parse_mode=ParseMode.HTML,
            reply_markup=Kb([[Btn("📱 افتح التطبيق", web_app=WebAppInfo(url=link))]]))

    async def cmd_trending(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        def build():
            out = []
            for q, n in self.db.trending():
                rows = self.db.search(q)
                out.append((q, n, rows[0] if rows else None))
            return out
        items = await asyncio.to_thread(build)
        await u.message.reply_text(trending_text(items), parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    async def cmd_rank(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        from . import market
        rank = await asyncio.to_thread(market.store_ranking, self.db)
        fakes = await asyncio.to_thread(market.fake_by_store, self.db)
        await u.message.reply_text(ranking_text(rank, fakes), parse_mode=ParseMode.HTML)

    async def cmd_fake(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        from . import market
        fakes = await asyncio.to_thread(market.fake_discounts, self.db)
        by_store = await asyncio.to_thread(market.fake_by_store, self.db)
        await u.message.reply_text(fake_text(fakes, by_store), parse_mode=ParseMode.HTML,
                                   disable_web_page_preview=True)

    async def cmd_index(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        from . import market
        idx = await asyncio.to_thread(market.index, self.db)
        text = market_text(idx)
        from .chart import draw
        png = await draw("index", idx["series"]) if idx["series"] else None
        if png and len(text) <= 1024:
            await u.message.reply_photo(png, caption=text, parse_mode=ParseMode.HTML)
            return
        if png:
            await u.message.reply_photo(png)
        await u.message.reply_text(text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    async def cmd_taqseet(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        user = self.db.ensure_user(u.effective_chat.id)
        tiers = self.db.installment_map(user["bank"], user["stores"].split(","))
        if not tiers:
            await u.message.reply_text("لسه مفيش عروض تقسيط بدون فوايد متسجلة، جرب كمان شوية.")
            return
        await u.message.reply_text(installment_map_text(tiers, user["bank"]), parse_mode=ParseMode.HTML,
                                   disable_web_page_preview=True)

    async def cmd_drops(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        """/drops: today's real cuts now, not only in the evening message."""
        text = (await asyncio.to_thread(self.phone_texts))["drops"][1]
        await u.effective_message.reply_text(
            text or "📉 لسه مفيش موبايل سعره نزل النهارده في المتجر الأرخص (2% أو أكتر). جرب كمان شوية.",
            parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    async def cmd_upgrade(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        """/upgrade: phones whose newer generation costs the same or less: don't buy the old one."""
        await u.effective_message.reply_text((await asyncio.to_thread(self.phone_texts))["upgrade"][1],
                                             parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    async def cmd_week(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        await self.weekly_report(force_chat=u.effective_chat.id)

    async def daily_digest(self, c) -> None:
        from datetime import datetime
        self.db.meta_set("digest_day", datetime.now(ZoneInfo("Africa/Cairo")).strftime("%Y-%m-%d"))
        drops_text = None
        try:
            import asyncio
            from . import webexport
            from .messages import drops_digest_text
            data = await asyncio.to_thread(webexport.build, self.db)
            drops_text = drops_digest_text(webexport.todays_drops(data["models"]))
        except Exception:
            log.exception("today's drops for the digest failed")
        for u in self.db.users():
            try:
                sections = ["mobiles"] + ([None] if (u["scope"] or "all") == "all" else [])
                for n, section in enumerate(sections):
                    text, kb = await asyncio.to_thread(self.top_message, None, section)
                    if kb:
                        await self.deliver(u["chat_id"], ("🌙 ملخص النهارده\n\n" if n == 0 else "") + text, kb, paced=False)
                if drops_text:
                    await self.deliver(u["chat_id"], drops_text, paced=False)
                longer = self.db.longer_installments(int(time.time()) - 86400)
                bank = u["bank"] if "bank" in u.keys() else None
                tiers = self.db.installment_map(bank, u["stores"].split(","), per_tier=1,
                                                tiers=(1000, 2000, 3000, 5000))
                text = installment_digest_text(longer, tiers, bank)
                if text:
                    await self.deliver(u["chat_id"], text, paced=False)
            except Exception:
                log.exception("daily digest failed for %s", u["chat_id"])

    def coupon_reach(self, store: str, coupon: str) -> int:
        """How many of the store's products carry this coupon, when that is most of them (a code for the whole
        store, like noon's 33AA on 3,000+ products); 0 for a code on some products only. Counted once an hour."""
        cache = self.__dict__.setdefault("_coupon_reach", {})
        hit = cache.get((store, coupon))
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
        con = self.db.reader()
        try:
            on, total = con.execute("SELECT SUM(coupon = ?), COUNT(*) FROM products WHERE store = ? AND oos_at IS NULL",
                                    (coupon, store)).fetchone()
        finally:
            if con is not self.db.con:
                con.close()
        n = int(on or 0) if on and total and on >= 100 and on >= total * 0.5 else 0
        cache[(store, coupon)] = (time.time(), n)
        return n

    @staticmethod
    def coupon_id(store: str, coupon: str) -> str:
        import hashlib
        return hashlib.md5(f"{store}|{coupon}".encode()).hexdigest()[:10]

    async def send_coupons(self, chat_id, store, coupon, phones, paced: bool = False, start: int = 0) -> None:
        reach = await asyncio.to_thread(self.coupon_reach, store, coupon) if not start else 0
        text = coupon_digest_text(STORE_LABELS.get(store, store), coupon, phones, self.cfg.favorite_brands,
                                  everywhere=reach, start=start)
        if reach:                                        # a code for the whole store: just the code and the store
            home = shop(STORE_HOME.get(store, ""))
            kb = Kb([[Btn(f"🛒 افتح {STORE_LABELS.get(store, store)}", url=home)]]) if home else None
            await self.deliver(chat_id, text, kb, paced=paced, prio=30)
            return
        rows = [[Btn(f"{n}. 🛒 {short_title(p.title, 30)}", url=self.stores[store].affiliate_url(p))]
                for n, p in enumerate(phones[start:start + 5], start + 1)]
        if len(phones) > start + 10:                     # the rest, 10 at a time, when asked
            nxt = start + 10
            rows.append([Btn(f"👀 الموبايلات اللي بعدهم ({nxt + 1}–{min(nxt + 10, len(phones))} من {len(phones)})",
                             callback_data=f"cpm:{self.coupon_id(store, coupon)}:{nxt}")])
        await self.deliver(chat_id, text, Kb(rows), paced=paced, prio=30)

    def top_message(self, brand: str | None, section: str | None = "mobiles") -> tuple[str, Kb | None]:
        deals = self.scanner.top_deals(brand, limit=10, section=section)
        what = "الموبايلات" if section == "mobiles" else ("كل الأقسام" if section is None else section)
        if not deals:
            if not self.scanner.last_run and not self.db.stats()["points"]:
                return "⏳ البوت بيعمل أول لفة على المتاجر دلوقتي. جرب /top كمان شوية.", None
            if brand:                                # "/top xyz": say what wasn't found, not "no phone deals"
                return (f"مفيش عروض قوية لـ <b>{html.escape(brand)}</b> دلوقتي.\n"
                        "جرب <code>/top</code> لكل العروض، أو <code>/top سامسونج</code> أو <code>/top لابتوب</code>"), None
            return f"مفيش عروض قوية في {what} دلوقتي. أول ما يظهر عرض هبعتلك 🔔", None
        lines = [f"🏆 <b>أحسن عروض {what} دلوقتي</b>" + (f" — {html.escape(brand)}" if brand else ""), ""]
        rows = []
        for n, (p, d) in enumerate(deals, 1):
            why = self.scanner.why(p, d)
            if why.startswith("📉"):
                why += f" (نزل {d.fell:.0f}%)"
            star = "⭐ " if (p.brand or "") in self.cfg.favorite_brands else ""
            other = d.cheapest_other
            cmp_txt = f"\n    🔎 {STORE_LABELS.get(other[0], other[0])}: {egp(other[1])}" if other else ""
            tax = {"unpaid": " · 🧾❌ مش مدفوع الضريبة"}.get(d.tax or "", "")
            if p.category != "mobiles" and not d.tax:
                tax = ""                                   # tax status matters for phones
            mk = product_key(p.brand, p.title, p.category) if p.category == "mobiles" else None
            if mk and mk.endswith("|0"):
                tax += "\n    💾❓ المساحة مش مكتوبة في الإعلان، اتأكد منها قبل ما تشتري"
            lines.append(f'{n}. {star}<a href="{html.escape(shop(p))}">{html.escape(short_title(p.title, 65))}</a>\n'
                         f"    💰 <b>{egp(p.price)}</b> · {STORE_LABELS.get(p.store, p.store)}\n    {why}{tax}{cmp_txt}")
            rows.append([Btn(f"{n}. 🛒 {short_title(p.title, 28)}", url=self.stores[p.store].affiliate_url(p))])
        rows.append([Btn(label, callback_data=f"tp:{key}") for label, key in
                     (("🔀 كله", "all"), ("📱 موبايلات", "mobiles"), ("💻 لابتوب", "لابتوب"), ("📺 شاشات", "تلفزيونات"))
                     if key != (section or "all") and find_section(key if key != "mobiles" else "موبايل") != section])
        return "\n".join(lines), Kb(rows)

    async def cmd_top(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        self.db.ensure_user(u.effective_chat.id)
        words = " ".join(c.args).strip()
        section, brand = None, None           # no words: the best of everything
        if words in ("كله", "الكل", "all", "كل"):
            section = None
        elif words:
            section = find_section(words) or "mobiles"
            if find_section(words) is None:
                brand = normalize_brand(None, words) or words.lower()
        text, kb = await asyncio.to_thread(self.top_message, brand, section)   # never freezes the other chats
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
            await u.message.reply_text("مفيش كوبونات شغالة دلوقتي. أول ما يظهر كوبون هبعتلك 🎟️")
            return
        for (store, coupon), phones in groups.items():
            code = coupon.partition(" — الكود: ")[2]
            if code and any(x["code"] == code for x in codes) and await asyncio.to_thread(self.coupon_reach, store, coupon):
                continue                                 # a code for the whole store, already in the list above
            if store in user["stores"].split(","):
                await self.send_coupons(u.effective_chat.id, store, coupon, phones)

    async def cmd_status(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        st = self.db.stats()
        lr = self.scanner.last_run
        lines = ["📊 <b>حالة البوت</b>",
                 f"📦 منتجات بنراقبها: {st['products']:,} (منهم {st['mobiles']:,} موبايل)",
                 "🏪 " + " · ".join(f"{STORE_LABELS.get(s, s)} {n:,}" for s, n in
                                   sorted(st["stores"].items(), key=lambda x: -x[1])),
                 f"🧾 قراءات أسعار محفوظة: {st['points']:,}"]
        if lr:
            mins = round((time.time() - lr["at"]) / 60)
            lines.append(f"🔄 آخر لفة: من {count(mins, 'm')} ({lr['products']:,} منتج في {lr['seconds']} ثانية، "
                         f"{lr['alerts']} تنبيه)")
            if lr.get("blocked"):
                lines.append("⏳ متوقف مؤقتاً: " + "، ".join(lr["blocked"]))
        else:
            lines.append("🔄 أول لفة شغالة دلوقتي...")
        if os.getenv("RUNNER") == "cloud":
            lines.append("☁️ شغال دلوقتي من: <b>السحابة (GitHub)</b> لأن اللابتوب مقفول: جوميا وبي تك ودريم 2000 "
                         "كاملين، ونون وأمازون جزئياً، والرد على الرسايل كل ربع ساعة.")
        elif os.getenv("RUNNER") == "server":
            lines.append("🖥️ شغال دلوقتي من: <b>السيرفر</b>: الرد فوري 24 ساعة، واللابتوب بيكمّل المتاجر اللي بترفض السيرفرات.")
        else:
            lines.append("💻 شغال دلوقتي من: <b>اللابتوب</b>: كل المتاجر كاملة والرد فوري.")
        await u.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

    async def cmd_list(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        chat = u.effective_chat.id
        ws, ks, ms = self.db.watches(chat), self.db.keywords(chat), self.db.model_watches(chat)
        if not ws and not ks and not ms:
            await u.message.reply_text("مش متابع حاجة لسه. جرب: <code>/watch ثلاجة توشيبا</code> أو ابعت لينك منتج.",
                                       parse_mode=ParseMode.HTML)
            return
        rows, lines = [], []
        if ms:
            lines.append("<b>📱 موبايلات بتتابعها في كل المتاجر:</b>")
            for m in ms:
                tg = self.db.meta_get(f"mtgt:{chat}:{m['model']}", "").partition(":")[2]
                t = f" · 🎯 هدفك {egp(float(tg))}" if tg else ""
                lines.append(f"• {html.escape(m['title'])} ← أقل سعر {egp(m['best'])}{t}")
                rows.append([Btn(f"❌ {short_title(m['title'], 30)}", callback_data=f"rmm:{self.db.model_id(m['model'])}")])
            lines.append("")
        if ws:
            lines.append("<b>🎯 منتجات بتتابعها:</b>")
            for w in ws:
                t = f" ← هدفك {egp(w['target'])}" if w["target"] else ""
                lines.append(f"• {html.escape(short_title(w['title'], 60))} — {egp(w['last_price'])}{t}")
                rows.append([Btn(f"❌ {short_title(w['title'], 30)}", callback_data=f"rmw:{w['key']}")])
        if ks:
            lines.append("\n<b>🔎 كلمات بتتابعها:</b>")
            for k in ks:
                t = f" ← هدفك {egp(k['target'])}" if k["target"] else ""
                b = f" (أرخص حاجة دلوقتي {egp(k['best'])})" if k["best"] else ""
                lines.append(f"• {html.escape(k['keyword'])}{t}{b}")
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

    # ---------- price search & keyword watches ----------
    async def answer_monthly(self, u: Update, user, monthly: float, words: str, query: str = "") -> None:
        bank = user["bank"]
        words, models = self.db.monthly_search(words, monthly, bank, user["stores"].split(","))
        if not models:
            mine = user["stores"].split(",")
            off = [s for s in INSTALLMENT_STORES if s not in mine]
            hidden = len(self.db.monthly_search(words, monthly, bank, mine + off)[1]) if off else 0
            head = (f"📅 مش لاقي {html.escape(words)} قسطه بدون فوايد لحد {egp(monthly)} في الشهر"
                    + (f" بكارت {html.escape(bank)}" if bank else "") + " 🤔\n")
            if hidden:                      # the plans are there, in stores this person switched off
                names = "، ".join(STORE_LABELS.get(s, s) for s in off)
                await u.message.reply_text(
                    head + f"بس في <b>{hidden}</b> موبايل ينفعوا في متاجر انت قافلها ({names}).\n"
                    "شغّلها من هنا وابعت تاني 👇",
                    parse_mode=ParseMode.HTML, reply_markup=self.stores_kb(u.effective_chat.id))
                return
            await u.message.reply_text(
                head + "التقسيط بدون فوايد بنعرفه من أورنج وفودافون وموبايلاتي و2B وXPRS وراية وجوميا وتريد لاين ودريم 2000. جرب مبلغ أكبر شوية.",
                parse_mode=ParseMode.HTML)
            return
        qid = str(abs(hash(query or words)) % 10**8)
        self._queries[qid] = query or words
        self.db.meta_set(f"q:{qid}", query or words)
        kb = Kb([[Btn("🔔 قولي لما موبايل أقوى يدخل القسط ده", callback_data=f"km:{qid}")]])
        await u.message.reply_text(monthly_text(words, monthly, models, self.db.installment, bank),
                                   parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=kb)

    def set_model_target(self, chat: int, model_key: str, best: float, pct: int) -> int:
        """'🎯 لو نزل 10%': quiet until the lowest price reaches best - pct%; time-stamped so the sync keeps the newest."""
        target = round(best * (1 - pct / 100))
        self.db.meta_set(f"mtgt:{chat}:{model_key}", f"{int(time.time())}:{target}")
        return target

    async def watch_model(self, chat: int, mid: str, pct: int | None = None) -> None:
        mk = self.db.model_by_id(mid)
        low = self.db.model_low(mk) if mk else None
        if low is None:
            await self.app.bot.send_message(chat, "الموبايل ده مش لاقيه في المتاجر دلوقتي. افتح التطبيق تاني واختاره.")
            return
        from .webexport import display_name
        title = display_name(mk, [low["title"]]) or short_title(low["title"], 90)    # "Oppo Reno 16F 5G 256GB"
        self.db.add_model_watch(chat, mk, title, low["last_price"])
        store = STORE_LABELS.get(low["store"], low["store"])
        if pct:                                  # the target was picked in the app
            target = self.set_model_target(chat, mk, low["last_price"], pct)
            await self.app.bot.send_message(
                chat, f"🎯 <b>تمام، بتابعلك {html.escape(title)}</b> في كل المتاجر.\n"
                      f"أرخص سعر دلوقتي {egp(low['last_price'])} في {store}.\n"
                      f"هبعتلك لما يوصل <b>{egp(target)}</b> أو أقل (نزول {pct}%).",
                parse_mode=ParseMode.HTML, reply_markup=Kb([[Btn("🔕 بطّل تتابعه", callback_data=f"rmm:{mid}")]]))
            return
        await self.app.bot.send_message(
            chat, f"🔔 <b>تمام، بتابعلك {html.escape(title)}</b> في كل المتاجر.\n"
                  f"أرخص سعر دلوقتي {egp(low['last_price'])} في {store}.\n"
                  "هبعتلك أول ما أي متجر ينزل تحت السعر ده.\n"
                  "🎯 ولو عايز تستنى نزول كبير بس، اختار هنا:",
            parse_mode=ParseMode.HTML, reply_markup=Kb([
                [Btn(f"🎯 لو نزل {p}%", callback_data=f"mt:{mid}:{p}") for p in (5, 10, 15)],
                [Btn("🔕 بطّل تتابعه", callback_data=f"rmm:{mid}")]]))

    async def send_model_alert(self, chat_id, w, row, back: bool = False) -> None:
        store = STORE_LABELS.get(row["store"], row["store"])
        drop = (w["best"] - row["last_price"]) / w["best"] * 100
        if back:            # it was sold out in every store
            lines = [f"🔔 <b>رجع متوفر!</b> {html.escape(w['title'])}", "",
                     f"كان خلصان في كل المتاجر، ورجع في {store} بـ <b>{egp(row['last_price'])}</b>"]
        else:
            lines = [f"📉 <b>سعر جديد أقل!</b> {html.escape(w['title'])}", "",
                     f"<b>{egp(row['last_price'])}</b> في {store}",
                     f"أرخص سعر كان {egp(w['best'])} (نزل {drop:.0f}%)"]
        plan = self.db.installment(row)
        if plan:
            lines.append(installments.line(plan, row["last_price"], short=True))
        mid = self.db.model_id(w["model"])
        kb = Kb([[Btn(f"🛒 افتح على {store}", url=shop(row))],
                 [Btn("📈 تاريخ السعر", callback_data=f"hist:{row['key']}"),
                  Btn("🔕 بطّل تتابعه", callback_data=f"rmm:{mid}")]])
        await self.deliver(chat_id, "\n".join(lines), kb, prio=self.db.PRIO_ASKED)

    async def send_monthly_alert(self, chat_id, k, monthly: float, row, months: int) -> None:
        store = STORE_LABELS.get(row["store"], row["store"])
        lines = [f"🆕 <b>دخل قسطك!</b> ({html.escape(k['keyword'])})", "",
                 f'<a href="{html.escape(shop(row))}"><b>{html.escape(short_title(row["title"], 120))}</b></a>',
                 f"💳 <b>{row['last_price'] / months:,.0f} ج.م × {installments._months_word(months)}</b> بدون فوايد"
                 f" = {egp(row['last_price'])} (نفس الكاش) في {store}"]
        kb = Kb([[Btn(f"🛒 افتح على {store}", url=shop(row))],
                 [Btn("📈 تاريخ السعر", callback_data=f"hist:{row['key']}")]])
        await self.deliver(chat_id, "\n".join(lines), kb, prio=self.db.PRIO_ASKED)

    async def answer_price(self, u: Update, query: str) -> None:
        query = query.strip()
        if len(query) < 2:
            await u.message.reply_text("اكتب اسم الحاجة اللي عايز تعرف سعرها، زي: <code>ثلاجة توشيبا</code>",
                                       parse_mode=ParseMode.HTML)
            return
        from .query import bare_budget, names_something, parse_budget, parse_monthly, small_talk, strip_question
        talk = small_talk(query)
        if talk == "help":
            await u.message.reply_text(HELP, parse_mode=ParseMode.HTML,
                                       reply_markup=Kb([[Btn("📋 كل الأوامر", callback_data="help:all")]]))
            return
        if talk:                                     # "اهلا" / "شكرا": not a product to search for
            await u.message.reply_text(
                ("أهلاً بيك 👋 " if talk == "hi" else "العفو 🙏 ")
                + "اكتب اسم أي حاجة وأقولك أرخص سعر، زي: <code>A57</code> أو <code>ثلاجة توشيبا</code>\n"
                "أو ميزانيتك: <code>موبايل تحت 15 الف</code>", parse_mode=ParseMode.HTML)
            return
        user = self.db.ensure_user(u.effective_chat.id)
        monthly, monthly_words = parse_monthly(query)
        if monthly:          # "موبايل قسطه 2000 في الشهر"
            await self.answer_monthly(u, user, monthly, monthly_words, query)
            return
        inst_only = bool(re.search(r"(?:^|\s)(?:بال)?(?:تقسيط|قسط|اقساط|أقساط)(?:\s|$)|installments?", query, re.I))
        if inst_only:   # "A57 تقسيط": only offers with an interest-free plan
            query = re.sub(r"(?:^|\s)(?:بال)?(?:تقسيط|قسط|اقساط|أقساط)(?=\s|$)|installments?", " ", query, flags=re.I).strip()
            query = re.sub(r"\s*(?:بدون|من غير)\s+(?:فوايد|فوائد)\s*", " ", query).strip() or query
        budget = parse_budget(query)
        if not budget.any and bare_budget(query) and not self.db.search(query):     # "ثلاجة 20000"
            query = bare_budget(query)
            budget = parse_budget(query)
        if budget.any and budget.words:
            section, models = self.db.budget_search(budget.words, budget.low, budget.high, user["stores"].split(","))
            fixed_words = None if models or section else self.db.corrected(budget.words)
            if fixed_words:                          # "سامسنج تحت 20 ألف"
                section2, models2 = self.db.budget_search(fixed_words, budget.low, budget.high, user["stores"].split(","))
                if models2 or section2:
                    section, models = section2, models2
                    budget = dataclasses.replace(budget, words=fixed_words)
            if models:
                qid = str(abs(hash(query)) % 10**8)
                self._queries[qid] = query
                self.db.meta_set(f"q:{qid}", query)
                kb = Kb([[Btn("🔔 قولي لما حاجة أقوى تدخل الميزانية", callback_data=f"kb:{qid}")]])
                head = f"🤔 قصدك: <b>{html.escape(fixed_words)}</b>؟\n\n" if fixed_words and budget.words == fixed_words else ""
                await u.message.reply_text(head + budget_text(budget, section, models), parse_mode=ParseMode.HTML,
                                           reply_markup=kb, disable_web_page_preview=True)
                return
            if section:
                await u.message.reply_text(
                    f"مش لاقي حاجة في الميزانية دي من اللي البوت شافه في آخر 3 أيام 🤔\n"
                    "جرب توسّع النطاق شوية، أو قوله يتابعلك: "
                    f"<code>/watch {html.escape(budget.words)} {int(budget.high or budget.low)}</code>",
                    parse_mode=ParseMode.HTML)
                return
            query = budget.words                     # not a section: search the words, filtered by price below
        elif budget.any or re.search(r"(?:^|\s)(?:تحت|اقل من|أقل من|في حدود|حوالي|ميزانيتي|معايا|عندي)\s*-?[\d٠-٩]", query):
            await u.message.reply_text("قولي نوع الحاجة مع الميزانية، زي: <code>موبايل تحت 15000</code> أو "
                                       "<code>لابتوب من 20 لـ 30 ألف</code>", parse_mode=ParseMode.HTML)
            return
        if not budget.any:
            query = strip_question(query)            # "بكام A57؟" -> "A57"
        if not names_something(query):               # "بكام؟", "-1", "قسط 0": no product named
            await u.message.reply_text(
                ("اكتب الموبايل اللي عايز تقسطه، زي: <code>A57 تقسيط</code>، أو قسطك في الشهر: "
                 "<code>موبايل قسطه 1500 في الشهر</code>") if inst_only else
                "اكتب اسم الحاجة اللي عايز تعرف سعرها، زي: <code>A57</code> أو <code>ثلاجة توشيبا</code>",
                parse_mode=ParseMode.HTML)
            return
        if re.fullmatch(r"(?:موبايل|موبايلات|تليفون|تلفون|هاتف|فون|mobile|phone|smart ?phone|لابتوب|لاب توب|laptop)s?",
                        query, re.I):                # one word for a whole section: the cheapest is a cable
            section = "لابتوب وكمبيوتر" if re.search(r"لاب|laptop", query, re.I) else "mobiles"
            await u.message.reply_text(
                f"قولي ميزانيتك وأرشحلك أقوى حاجة بيها، زي: <code>{html.escape(query)} تحت 15 الف</code>\n"
                f"أو اكتب الموديل، زي: <code>{'A57' if section == 'mobiles' else 'لابتوب i7'}</code>",
                parse_mode=ParseMode.HTML,
                reply_markup=Kb([[Btn("🏆 أحسن العروض دلوقتي", callback_data=f"tp:{section}")]]))
            return
        rows = [r for r in self.db.search(query) if r["store"] in user["stores"].split(",")
                and (budget.low is None or r["last_price"] >= budget.low)
                and (budget.high is None or r["last_price"] <= budget.high)]
        fixed = None
        from .addons import nobody
        if not rows and not budget.any and (none := nobody(query, self.db)):      # "بطارية a57": understood, and nobody sells one
            await u.message.reply_text(none + f"\nأول ما ينزل أقولك: <code>/watch {html.escape(query)}</code>", parse_mode=ParseMode.HTML)
            return
        if not rows:                                 # a typo? "سامسنج" -> "سامسونج"
            fixed = self.db.corrected(query)
            if fixed:
                rows = [r for r in self.db.search(fixed) if r["store"] in user["stores"].split(",")
                        and (budget.low is None or r["last_price"] >= budget.low)
                        and (budget.high is None or r["last_price"] <= budget.high)]
                if rows:
                    query = fixed
                else:
                    fixed = None
        if inst_only and rows:
            with_plan = [r for r in rows if self.db.installment(r)]
            if not with_plan:
                await u.message.reply_text(
                    f"💳 لقيت \"{html.escape(query)}\" بس مفيش عرض تقسيط بدون فوايد عليه دلوقتي في المتاجر اللي بنتابعها.\n"
                    "التقسيط بدون فوايد بنعرفه من أورنج وفودافون وموبايلاتي و2B وXPRS وراية وجوميا وتريد لاين ودريم 2000.", parse_mode=ParseMode.HTML)
                return
            rows = with_plan
        if not rows and budget.any:
            near = [r for r in self.db.search(query) if r["store"] in user["stores"].split(",")] if budget.high else []
            near = min((r for r in near if r["last_price"] > budget.high), key=lambda r: r["last_price"], default=None)
            await u.message.reply_text(
                f"مش لاقي \"{html.escape(query)}\" في الميزانية دي من اللي البوت شافه في آخر 3 أيام 🤔\n"
                + (f"أرخص سعر ليه دلوقتي <b>{near['last_price']:,.0f} ج.م</b> في "
                   f"{html.escape(STORE_LABELS.get(near['store'], near['store']))}.\n" if near else "")
                +
                "جرب توسّع النطاق، أو قوله يتابعلك ويبعتلك أول ما توصل للسعر ده:\n"
                f"<code>/watch {html.escape(query)} {int(budget.high or budget.low)}</code>",
                parse_mode=ParseMode.HTML)
            return
        if not rows:
            await u.message.reply_text(
                f"مش لاقي \"{html.escape(query)}\" في اللي البوت شافه في آخر 3 أيام 🤔\n"
                "جرب كلمة تانية أو اكتبها بالعربي/الإنجليزي. البوت لسه بيلف على كل الأقسام، فممكن تظهر بعد شوية.\n"
                f"وتقدر تقوله يتابعها ويبعتلك أول ما تظهر: <code>/watch {html.escape(query)}</code>",
                parse_mode=ParseMode.HTML)
            return
        try:
            self.db.log_search(query, u.effective_chat.id)
        except Exception:
            log.exception("search log failed")
        rows = ready_first(rows)
        keys = [r["key"] for r in rows[:300] if ready(r) == ready(rows[0])]
        stats = self.db.price_stats(keys, 0)
        stats30 = self.db.price_stats(keys, int(time.time()) - 30 * DAY)
        qid = str(abs(hash(query)) % 10**8)
        self._queries[qid] = query
        self.db.meta_set(f"q:{qid}", query)   # the button may be pressed after a restart
        buttons = [[Btn("🔔 تابعلي البحث ده", callback_data=f"kw:{qid}")],
                   [Btn(f"🛒 أرخص واحد ({STORE_LABELS.get(rows[0]['store'], rows[0]['store'])})", url=shop(rows[0]))]]
        shown, note = self.not_that_one(query, rows)
        app_btn = self.app_button(shown, u.effective_chat.type)
        if app_btn:
            buttons.append([app_btn])
        kb = Kb(buttons)
        verdict = self.db.price_verdict(self.db.model_keys(rows[0]), rows[0]["last_price"])
        text = note + price_text(shown, rows, stats, stats30, verdict=verdict, plan_of=self.db.installment,
                          installments_only=inst_only, bank=user["bank"])
        sized = next((r for r in rows[:10] if (r["model_key"] or "").count("|") >= 2
                      and (r["model_key"] or "").split("|")[2] not in ("", "0")), None)
        base = lambda r: "|".join((r["model_key"] or r["key"]).split("|")[:2])
        if sized and base(sized) != base(rows[0]):
            sized = None                         # a mixed list ("سامسونج"): a tip would name no phone
        tip = self.db.storage_tip(sized, user["stores"].split(",")) if sized else None
        if tip:
            gb = lambda n: f"{n // 1024}TB" if n >= 1024 else f"{n}GB"
            size = f"<b>{gb(tip['size'])}</b> (بدل الـ {gb(int(sized['model_key'].split('|')[2]))})"
            extra = (f"وأرخص بـ {-tip['extra']:,.0f} ج.م" if tip["extra"] < -1 else "بنفس السعر"
                     if tip["extra"] <= 1 else f"بفرق {tip['extra']:,.0f} ج.م بس")
            text += (f'\n\n💡 نسخة الـ {size} {extra}: <a href="{html.escape(shop(tip["row"]))}">'
                     f'{tip["row"]["last_price"]:,.0f} ج.م في {STORE_LABELS.get(tip["row"]["store"], tip["row"]["store"])}</a>')
        older = self.older_model_line(rows[0]) or self.newer_model_line(rows[0])
        if older:
            text += "\n\n" + older
        if fixed:
            text = f"🤔 قصدك: <b>{html.escape(fixed)}</b>؟\n\n" + text
        await u.message.reply_text(text, parse_mode=ParseMode.HTML,
                                   reply_markup=kb, disable_web_page_preview=True)

    def not_that_one(self, query: str, rows) -> tuple[str, str]:
        """(what the answer is about, the line that says it isn't what was asked). "S26 512" was answered with the
        S26 FE's price under the S26's name."""
        from .addons import note
        from .webexport import display_name
        from .exact import missing
        if line := note(query, rows, self.db):         # "اسكرينة a57": a cover that comes with one
            return query, line
        miss = self.db.missing_phone(query, rows)
        if not miss:
            return (query, "") if not missing(query, rows) else (
                short_title(rows[0]["title"], 60),
                f"⚠️ مش لاقي <b>{html.escape(query)}</b> في أي متجر دلوقتي. أقرب حاجة ليه:\n\n")
        gb = lambda n: f"{n // 1024}TB" if n >= 1024 else f"{n}GB"
        rows = [r for r in rows if (r["model_key"] or "").count("|") >= 2 and r["model_key"].split("|")[2] != "0"] or rows
        name = display_name(rows[0]["model_key"] or "", [rows[0]["title"]]) or short_title(rows[0]["title"], 60)
        kind, size = miss
        if kind == "model":
            return name, f"⚠️ مش لاقي <b>{html.escape(query)}</b> في أي متجر دلوقتي. أقرب حاجة ليه:\n\n"
        if kind == "net":
            return name, (f"⚠️ مش لاقي نسخة <b>{size}G</b> منه في أي متجر دلوقتي. الموجود:\n\n")
        have = sorted({int(r["model_key"].split("|")[2]) for r in rows})
        name = re.sub(r"\s*\d+\s*[GT]B$", "", name) if len(have) > 1 else name
        return name, (f"⚠️ مساحة <b>{gb(size)}</b> مش موجودة في أي متجر دلوقتي. الموجود: "
                      f"<b>{'، '.join(gb(n) for n in have)}</b>\n\n")

    def older_model_line(self, row) -> str | None:
        """Last year's model at the same storage, when it is clearly cheaper: is the new one worth it?"""
        from .verify import previous_model
        prev = previous_model(row["model_key"] or "") if (row["model_key"] or "").count("|") >= 2 else None
        low = self.db.model_low(prev) if prev else None
        if not low:
            return None
        d = row["last_price"] - low["last_price"]
        if d <= 0 or d / row["last_price"] > 0.6:     # dearer, or another class of phone
            return None
        from .webexport import display_name
        name = display_name(prev, [low["title"]]) or low["title"][:60]
        return (f'⏮ الجيل اللي قبله أرخص بـ {d:,.0f} ج.م ({d / row["last_price"]:.0%}): '
                f'<a href="{html.escape(shop(low))}">{html.escape(name)}</a> '
                f'بـ {low["last_price"]:,.0f} في {STORE_LABELS.get(low["store"], low["store"])}')

    def newer_model_line(self, row) -> str | None:
        """Next year's model at the same storage when it costs at most 15% more: often worth the step up."""
        from .verify import next_model
        from .webexport import display_name
        nxt = next_model(row["model_key"] or "") if (row["model_key"] or "").count("|") >= 2 else None
        low = self.db.model_low(nxt) if nxt else None
        if not low:
            return None
        d = low["last_price"] - row["last_price"]
        if d / row["last_price"] > 0.15:
            return None
        name = html.escape(display_name(nxt, [low["title"]]) or low["title"][:60])
        how = "بنفس السعر أو أرخص" if d <= 0 else f"بـ {d:,.0f} ج.م زيادة بس ({d / row['last_price']:.0%})"
        return (f'⏭ الجيل الأحدث {how}: <a href="{html.escape(shop(low))}">{name}</a> '
                f'بـ {low["last_price"]:,.0f} في {STORE_LABELS.get(low["store"], low["store"])}')

    async def cmd_price(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        await self.answer_price(u, " ".join(c.args))

    def _from_own_search(self, u: Update) -> bool:
        """A result someone picked from '@bot ...' search: a message to show, not a question to answer."""
        via = getattr(u.message, "via_bot", None)
        return via is not None and via.id == self.app.bot.id

    async def on_unknown_command(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        """'/notacommand' (a typo, or an old command): say so instead of staying quiet."""
        await u.message.reply_text("🤔 مش عارف الأمر ده. اكتب /help تشوف اللي أقدر أعمله، أو اكتب اسم أي حاجة "
                                   "وأقولك سعرها.")

    async def on_text(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        if self._from_own_search(u):
            return
        if len(u.message.text or "") > 300:              # a pasted article, not a product name
            await u.message.reply_text("📏 الرسالة طويلة أوي. اكتب اسم الحاجة بس، زي: <code>A57</code> أو "
                                       "<code>ثلاجة توشيبا</code>", parse_mode=ParseMode.HTML)
            return
        m = re.match(r"\s*(?:قارن|قارنلي|compare)\s+(?:بين\s+)?(.+)", u.message.text or "", re.I)
        if m:
            await self.cmd_compare(u, c, m.group(1))
            return
        from .query import parse_offer
        offer = parse_offer(u.message.text or "")
        if offer and await self.answer_offer(u, *offer):
            return
        await self.answer_price(u, u.message.text)

    async def answer_offer(self, u: Update, offered: float, words: str) -> bool:
        """'S26 بـ 45000 كويس؟': a price from a shop, against the cheapest online. False when the phone isn't found."""
        user = self.db.ensure_user(u.effective_chat.id)
        side = self._compare_side(words, user["stores"].split(","))
        if side is None:
            return False
        r = side["row"]
        store = STORE_LABELS.get(r["store"], r["store"])
        text = offer_text(short_title(r["title"], 80), offered, r["last_price"], store, side["stores"],
                          side["low30"], tax_unpaid=r["tax"] == "unpaid", phone=r["category"] == "mobiles")
        kb = Kb([[Btn(f"🛒 افتح على {store}", url=shop(r))],
                 [Btn("📈 تاريخ السعر", callback_data=f"hist:{r['key']}")]])
        await u.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True)
        return True

    def _add_keyword(self, chat: int, words: str, target: float | None) -> tuple[str, list]:
        user = self.db.ensure_user(chat)
        rows = self.scanner.keyword_matches(words, user["stores"])
        self.db.add_keyword(chat, words, target, rows[0]["last_price"] if rows else None)
        return words, rows

    async def cmd_watch(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        text = " ".join(c.args).strip()
        from .query import has_budget_words, parse_budget
        budget = parse_budget(text)
        if budget.any and budget.words and has_budget_words(text):   # "تحت 15000", not "توشيبا 15000"
            await self.start_budget_watch(u.effective_chat.id, text, budget, u.message.reply_text)
            return
        m = re.search(r"(\d[\d,]{2,})\s*(?:ج|جنيه|egp)?\s*$", text)
        target = None
        if m and len(text[:m.start()].strip()) >= 2:
            target = float(m.group(1).replace(",", ""))
            text = text[:m.start()].strip()
        if len(text) < 2:
            await u.message.reply_text("اكتب كده: <code>/watch ثلاجة توشيبا 15000</code> (السعر اختياري)",
                                       parse_mode=ParseMode.HTML)
            return
        words, rows = self._add_keyword(u.effective_chat.id, text, target)
        msg = [f"✅ هتابعلك: <b>{html.escape(words)}</b>"]
        if rows:
            msg.append(f'💰 أرخص حاجة دلوقتي: <b>{egp(rows[0]["last_price"])}</b> في '
                       f'{STORE_LABELS.get(rows[0]["store"], rows[0]["store"])}')
        else:
            msg.append("لسه مش لاقيها، أول ما تظهر في أي متجر هبعتلك.")
        msg.append(f"🎯 هبعتلك أول ما توصل {egp(target)} أو أقل" if target else "🔔 هبعتلك كل ما أرخص واحدة ترخص")
        await u.message.reply_text("\n".join(msg), parse_mode=ParseMode.HTML)

    async def start_budget_watch(self, chat: int, text: str, budget, reply) -> None:
        user = self.db.ensure_user(chat)
        self.db.add_keyword(chat, text, None, None)
        section, models = self.db.budget_search(budget.words, budget.low, budget.high, user["stores"].split(","))
        msg = [f"✅ هتابعلك ميزانية: <b>{html.escape(text)}</b>",
               "🔔 هبعتلك أول ما موديل كان أغلى من ميزانيتك ينزل ويدخل فيها."]
        if models:
            top = models[0]["row"]
            msg.append(f'💪 أقوى حاجة في الميزانية دلوقتي: <a href="{html.escape(shop(top))}">'
                       f'{html.escape(short_title(top["title"], 60))}</a> بـ <b>{egp(top["last_price"])}</b>')
        await reply("\n".join(msg), parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    async def send_budget_alert(self, chat_id, k, budget, row, before, n_stores) -> None:
        store = STORE_LABELS.get(row["store"], row["store"])
        lines = [f"🆕 <b>دخل ميزانيتك!</b> ({html.escape(k['keyword'])})", "",
                 f'<a href="{html.escape(shop(row))}"><b>{html.escape(short_title(row["title"], 120))}</b></a>',
                 f"💰 <b>{egp(row['last_price'])}</b> في {store} · كان بـ {egp(before)} من كام يوم"]
        if row["tax"] == "unpaid":
            lines.append("🧾❌ مش مدفوع الضريبة")
        verdict = self.db.price_verdict(self.db.model_keys(row), row["last_price"])
        if verdict:
            lines.append(verdict)
        kb = Kb([[Btn(f"🛒 افتح على {store}", url=shop(row))],
                 [Btn("📈 تاريخ السعر", callback_data=f"hist:{row['key']}")]])
        await self.deliver(chat_id, "\n".join(lines), kb, prio=self.db.PRIO_ASKED)

    async def send_keyword_alert(self, chat_id, k, rows, previous) -> None:
        text = keyword_alert_text(k["keyword"], rows, previous, k["target"])
        kb = Kb([[Btn(f"🛒 افتح على {STORE_LABELS.get(rows[0]['store'], rows[0]['store'])}", url=shop(rows[0]))]])
        await self.deliver(chat_id, text, kb, prio=self.db.PRIO_ASKED)

    def scope_kb(self, chat: int) -> Kb:
        cur = self.db.ensure_user(chat)["scope"] or "all"
        return Kb([[Btn(("✅ " if cur == "all" else "") + "كل المنتجات", callback_data="sc:all")],
                   [Btn(("✅ " if cur == "mobiles" else "") + "الموبايلات بس", callback_data="sc:mobiles")]])

    async def cmd_scope(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        await u.message.reply_text("التنبيهات التلقائية تبقى على إيه؟\n(البحث والمتابعة شغالين على كل حاجة في الحالتين)",
                                   reply_markup=self.scope_kb(u.effective_chat.id))

    # ---------- buttons ----------
    async def on_button(self, u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
        q = u.callback_query
        chat = q.message.chat.id
        action, _, arg = q.data.partition(":")
        if action == "help":
            await q.answer()
            await c.bot.send_message(chat, HELP_ALL, parse_mode=ParseMode.HTML)
        elif action == "cpm":                      # the next 10 phones a coupon works on
            cid, _, start = arg.partition(":")
            groups = await asyncio.to_thread(self.scanner.coupon_groups)
            hit = next(((st, cp, ph) for (st, cp), ph in groups.items() if self.coupon_id(st, cp) == cid), None)
            if not hit or not start.isdigit() or int(start) >= len(hit[2]):
                await q.answer("الكوبون ده خلص أو اتغير. اكتب /coupons تشوف الشغال دلوقتي", show_alert=True)
                return
            await q.answer()
            await self.send_coupons(chat, hit[0], hit[1], hit[2], start=int(start))
        elif action == "tw":
            self.db.ensure_user(chat)
            self.db.add_watch(chat, arg, None)
            await q.answer("✅ هبعتلك لما سعره ينزل")
        elif action == "hist":
            await q.answer()
            await self.send_history(chat, arg)
        elif action == "rmw":
            self.db.remove_watch(chat, arg)
            await q.answer("اتشال ✅")
        elif action == "rmk":
            if not arg.isdigit():
                await q.answer()
                return
            self.db.remove_keyword_id(chat, int(arg))
            await q.answer("اتشالت ✅")
        elif action == "mt":                       # a model watch told only at a deeper drop
            mid, _, pct = arg.rpartition(":")
            w = next((w for w in self.db.model_watches(chat) if self.db.model_id(w["model"]) == mid), None)
            if not w or not pct.isdigit():
                await q.answer("مش لاقي المتابعة دي")
                return
            target = self.set_model_target(chat, w["model"], w["best"], int(pct))
            await q.answer(f"تمام: هبعتلك لما يوصل {target:,} ج.م أو أقل", show_alert=True)
            await q.edit_message_reply_markup(Kb([[Btn(f"✅ هدفك {target:,} ج.م (نزول {pct}%)", callback_data="noop:")],
                                                  [Btn("🔕 بطّل تتابعه", callback_data=f"rmm:{mid}")]]))
        elif action == "rmm":
            mk = next((w["model"] for w in self.db.model_watches(chat) if self.db.model_id(w["model"]) == arg), None)
            if mk:
                self.db.remove_model_watch(chat, mk)
            await q.answer("بطّلت أتابعه ✅")
        elif action == "st":
            on = self.db.ensure_user(chat)["stores"].split(",")
            on = [s for s in on if s != arg] if arg in on else on + [arg]
            self.db.set_user(chat, stores=",".join(s for s in ALL_STORES.split(",") if s in on))
            await q.answer()
            await q.edit_message_reply_markup(self.stores_kb(chat))
        elif action == "tp":
            await q.answer()
            section = None if arg == "all" else ("mobiles" if arg == "mobiles" else find_section(arg))
            text, kb = await asyncio.to_thread(self.top_message, None, section)
            await c.bot.send_message(chat, text, parse_mode=ParseMode.HTML, reply_markup=kb,
                                     disable_web_page_preview=True)
        elif action == "km":
            query = self._queries.get(arg) or self.db.meta_get(f"q:{arg}") or None
            if not query:
                await q.answer("ابعت البحث تاني الأول")
                return
            self.db.add_keyword(chat, query, None, None)
            await q.answer("✅ هتابعلك القسط ده")
            await c.bot.send_message(chat, f"✅ هتابعلك: <b>{html.escape(query)}</b>\n"
                                     "🔔 هبعتلك أول ما موبايل جديد يبقى قسطه بدون فوايد في حدود المبلغ ده "
                                     "(نزل سعره، أو بقى عليه تقسيط أطول).", parse_mode=ParseMode.HTML)
        elif action == "kb":
            query = self._queries.get(arg) or self.db.meta_get(f"q:{arg}") or None
            if not query:
                await q.answer("ابعت البحث تاني الأول")
                return
            from .query import parse_budget
            await q.answer("✅ هتابعلك الميزانية دي")
            await self.start_budget_watch(chat, query, parse_budget(query),
                                          lambda text, **kw: c.bot.send_message(chat, text, **kw))
        elif action == "kw":
            query = self._queries.get(arg) or self.db.meta_get(f"q:{arg}") or None
            if not query:
                await q.answer("ابعت البحث تاني الأول")
                return
            words, rows = self._add_keyword(chat, query, None)
            await q.answer("✅ هبعتلك كل ما أرخص واحدة ترخص")
        elif action == "bk":
            self.db.ensure_user(chat)
            bank = None if arg == "-" or not arg.isdigit() or int(arg) >= len(installments.BANKS) \
                else installments.BANKS[int(arg)]
            self.db.set_user(chat, bank=bank)
            await q.answer(f"تمام ✅ {bank}" if bank else "تمام ✅")
            await q.edit_message_reply_markup(self.bank_kb(chat))
        elif action == "nt":
            self.db.ensure_user(chat)
            if arg not in ("0", "1"):
                await q.answer()
                return
            self.db.set_user(chat, night=int(arg))
            await q.answer("تمام ✅")
            await q.edit_message_reply_markup(self.night_kb(chat))
        elif action == "sc":
            self.db.ensure_user(chat)
            if arg not in ("all", "mobiles"):
                await q.answer()
                return
            self.db.set_user(chat, scope=arg)
            await q.answer("تمام ✅")
            await q.edit_message_reply_markup(self.scope_kb(chat))
        elif action == "dr":
            self.db.ensure_user(chat)
            if not arg.isdigit() or not 1 <= int(arg) <= 90:
                await q.answer()
                return
            self.db.set_user(chat, min_drop=int(arg))
            await q.answer(f"تمام: {arg}% أو أكتر")
            await q.edit_message_reply_markup(self.drop_kb(chat))
        else:
            await q.answer()

    def run(self) -> None:
        from . import handoff
        if not handoff.enabled():
            self.app.run_polling(allowed_updates=Update.ALL_TYPES)
            return
        asyncio.run(self._run_with_handoff())

    async def a_server_answers(self) -> bool:
        """Is a server answering Telegram? Points Telegram at the first one that is well (servers.py). Without SERVERS:
        the older kind, a machine that asks Telegram itself and leaves its heartbeat on GitHub."""
        from telegram.error import NetworkError, TimedOut
        from . import handoff, servers
        if not servers.listed():
            return await handoff.server_is_on()
        try:
            await self.referee.look()
        except (NetworkError, TimedOut) as e:        # our own connection: as it was a minute ago
            log.info("servers: can't ask Telegram who answers (%s)", type(e).__name__)
        handoff.SERVER_ON = self.referee.main        # it also sends the evening summary
        return self.referee.active is not None

    async def _run_with_handoff(self) -> None:
        """Like run_polling, but never polls while a server or a cloud run is answering Telegram (see servers.py and
        handoff.py)."""
        from telegram.error import Conflict, NetworkError, TimedOut
        from . import handoff, servers, worker
        app = self.app
        self.referee = servers.Referee(app.bot)
        from .watchdog import Watchdog, keep_beating
        self._dog = Watchdog().start()                  # a frozen bot restarts itself (see watchdog.py)
        self._beats = asyncio.create_task(keep_beating(self._dog))
        await app.initialize()
        if app.post_init:
            await app.post_init(app)
        await asyncio.to_thread(worker.load_lists, self)     # before the first question: /top as it was
        await app.start()                   # job queue + update dispatcher
        offset, next_check, waiting_logged, failures, outage = None, 0.0, False, 0, False
        answering = False

        async def take(updates) -> None:
            nonlocal offset
            for u in updates:
                offset = u.update_id + 1
                await app.update_queue.put(u)

        try:
            await handoff.heartbeat()       # from now on, new cloud runs stay quiet
            while True:
                if time.time() >= next_check:
                    if outage:              # back after a long outage: claim the bot before polling
                        await handoff.heartbeat()
                    if answering and offset is not None and servers.listed():
                        # Telegram counts a message as answered when we ask for the next one. Said before a server may
                        # take over, or it would get the last message again and answer it twice
                        try:
                            while got := await app.bot.get_updates(offset=offset, timeout=0,
                                                                   allowed_updates=Update.ALL_TYPES):
                                await take(got)
                        except (NetworkError, TimedOut):
                            pass
                    if await self.a_server_answers():
                        if answering or not waiting_logged:
                            log.info("handoff: the server answers Telegram, the laptop only crawls and alerts")
                        answering, waiting_logged = False, True
                        await asyncio.sleep(60)
                        continue
                    if await handoff.cloud_is_answering():
                        answering = False
                        if not waiting_logged:
                            log.info("handoff: a cloud run is answering Telegram, waiting for it to finish")
                            waiting_logged = True
                        await asyncio.sleep(20)
                        continue
                    if waiting_logged:
                        log.info("handoff: nobody else is answering, the laptop answers Telegram again")
                        waiting_logged = False
                    next_check = time.time() + 60
                try:
                    if not answering:
                        await self.referee.release()      # a webhook left behind makes Telegram refuse us
                    updates = await app.bot.get_updates(offset=offset, timeout=25, allowed_updates=Update.ALL_TYPES)
                    if not answering:
                        log.info("handoff: the laptop is answering Telegram")
                        answering = True
                    failures = 0
                except Conflict:
                    answering = False
                    log.warning("handoff: Telegram says another copy is polling; stepping back")
                    next_check = 0
                    await asyncio.sleep(30)
                    continue
                except (NetworkError, TimedOut) as e:
                    failures += 1
                    if failures in (1, 10) or failures % 60 == 0:
                        log.info("handoff: no connection to Telegram (%s)", e)
                    await asyncio.sleep(min(30, 2 * failures))
                    if failures >= 3:       # a real outage: the cloud may have taken over meanwhile
                        next_check, outage = 0, True
                    continue
                outage = False
                await take(updates)
        finally:
            await app.stop()
            await app.shutdown()
