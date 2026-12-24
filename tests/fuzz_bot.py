"""The whole bot, end to end, with no Telegram and no internet.

Every update goes through the real Application (the same handlers and filters as in production). Whatever the
bot would send to Telegram is caught by a fake request class and checked the way Telegram checks it:
the HTML parses with Telegram's tags only, the text is at most 4096 characters and not empty, buttons are valid,
callback data is at most 64 bytes. Every socket is blocked, so no store is fetched and nothing reaches Telegram.

    DB=D:/pricebot_lab/fuzz.db venv/Scripts/python tests/fuzz_bot.py      (a COPY of the live DB: it writes)
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import re
import socket
import sys
import time
import traceback
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DB = os.environ.get("DB")
if not DB or Path(DB).resolve() == (ROOT / "pricebot.db").resolve():
    sys.exit("give DB=<a copy of pricebot.db>: the test writes to it")
os.environ["BOT_TOKEN"] = "123456:FUZZ-not-a-real-token"          # set before config reads .env (setdefault)
os.environ["DB_PATH"] = DB
os.environ["DB_WAL"] = "1"                                         # as the live bot opens it
os.environ["WEBAPP_DIR"] = str(Path(DB).parent / "fuzz_webapp")
os.environ.setdefault("WEBAPP_URL", "https://example.invalid/app/")


# ---------- no internet at all ----------
class NoNetwork(OSError):
    pass


_LOCAL = ("127.0.0.1", "::1", "localhost")
_connect, _connect_ex, _getaddrinfo = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo


def _host(address):
    return address[0] if isinstance(address, tuple) else address


def _guard(real):
    def wrapped(self, address, *a):
        if _host(address) not in _LOCAL:          # the event loop talks to itself on 127.0.0.1; nothing else
            raise NoNetwork(f"network is blocked in the fuzz test: {address}")
        return real(self, address, *a)
    return wrapped


def _getaddrinfo_local(host, *a, **k):
    if host not in _LOCAL:
        raise NoNetwork(f"network is blocked in the fuzz test: {host}")
    return _getaddrinfo(host, *a, **k)


socket.socket.connect = _guard(_connect)
socket.socket.connect_ex = _guard(_connect_ex)
socket.getaddrinfo = _getaddrinfo_local

import httpx  # noqa: E402

STORE_REQUESTS: list[str] = []


def _store_reply(request: httpx.Request) -> httpx.Response:
    STORE_REQUESTS.append(str(request.url))
    return httpx.Response(404, text="not found (fuzz)")


_RealClient = httpx.AsyncClient


class _OfflineClient(_RealClient):
    def __init__(self, *a, **k):
        k["transport"] = httpx.MockTransport(_store_reply)
        k.pop("http2", None)
        super().__init__(*a, **k)


httpx.AsyncClient = _OfflineClient

from telegram import Update  # noqa: E402
from telegram.request import BaseRequest  # noqa: E402

# ---------- what Telegram accepts ----------
TAGS = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "a", "code", "pre", "tg-spoiler",
        "span", "blockquote", "tg-emoji"}


class TgHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.stack, self.errors, self.text = [], [], []

    def handle_starttag(self, tag, attrs):
        if tag not in TAGS:
            self.errors.append(f"tag <{tag}> is not allowed")
        if tag == "a":
            href = dict(attrs).get("href") or ""
            if not re.match(r"(https?|tg)://", href):
                self.errors.append(f"bad link {href[:60]!r}")
        self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"</{tag}> closes {self.stack[-1:] or 'nothing'}")
        else:
            self.stack.pop()

    def handle_data(self, data):
        self.text.append(data)

    def handle_entityref(self, name):
        if name not in ("lt", "gt", "amp", "quot"):
            self.errors.append(f"&{name}; is not a Telegram entity")
        self.text.append("x")

    def handle_charref(self, name):
        self.text.append("x")


def check_html(text: str) -> list[str]:
    p = TgHTML()
    p.feed(text)
    p.close()
    errs = p.errors + ([f"unclosed {p.stack}"] if p.stack else [])
    # a bare '<' or '&' that isn't a tag or an entity breaks Telegram's parser too
    for m in re.finditer(r"<(?!/?[a-z-]+[ >/])|&(?!(lt|gt|amp|quot|#\d+|#x[0-9a-f]+);)", text, re.I):
        errs.append(f"unescaped {m.group()!r} at {m.start()}: …{text[max(0, m.start() - 30):m.start() + 10]!r}")
    visible = "".join(p.text)
    if not visible.strip():
        errs.append("empty message")
    if len(visible) > 4096:
        errs.append(f"too long: {len(visible)} characters")
    return errs


def check_markup(markup) -> list[str]:
    if not markup:
        return []
    if isinstance(markup, str):
        markup = json.loads(markup)
    errs = []
    for row in markup.get("inline_keyboard", []):
        for b in row:
            if not b.get("text"):
                errs.append("button without text")
            cd = b.get("callback_data")
            if cd is not None and len(cd.encode()) > 64:
                errs.append(f"callback_data over 64 bytes: {cd!r}")
            for k in ("url",):
                if k in b and not re.match(r"(https?|tg)://", b[k]):
                    errs.append(f"button url {b[k][:60]!r}")
            if "web_app" in b and not b["web_app"]["url"].startswith("https://"):
                errs.append("web_app not https")
            keys = {"callback_data", "url", "web_app", "switch_inline_query", "switch_inline_query_current_chat",
                    "switch_inline_query_chosen_chat", "copy_text", "login_url", "pay", "callback_game"}
            if not keys & set(b):
                errs.append(f"button with no action: {b}")
    return errs


SENT: list[tuple[str, dict]] = []
TIMES: list[tuple[float, str]] = []
PROBLEMS: list[str] = []
CURRENT = {"input": ""}
_msg_id = [1000]


class FakeTelegram(BaseRequest):
    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    @property
    def read_timeout(self):
        return 5

    async def do_request(self, url, method, request_data=None, **_):
        api = url.rsplit("/", 1)[-1]
        params = request_data.parameters if request_data else {}
        SENT.append((api, params))
        if os.environ.get("DUMP") and ("text" in params or "caption" in params):
            with open(os.environ["DUMP"], "a", encoding="utf-8") as f:
                f.write(f"\n===== {CURRENT['input'][:120]} → {api}\n{params.get('text') or params.get('caption')}\n")
        where = f"[{CURRENT['input'][:80]!r} → {api}]"
        text_key = "text" if "text" in params else "caption" if "caption" in params else None
        if text_key:
            if params.get("parse_mode") == "HTML":
                for e in check_html(params[text_key]):
                    PROBLEMS.append(f"{where} {e}")
            elif not str(params[text_key]).strip():
                PROBLEMS.append(f"{where} empty text")
            if api == "sendPhoto" and len(params.get("caption", "")) > 1024:
                PROBLEMS.append(f"{where} caption over 1024")
        for e in check_markup(params.get("reply_markup")):
            PROBLEMS.append(f"{where} {e}")
        if api == "answerInlineQuery":
            res = params.get("results")
            res = json.loads(res) if isinstance(res, str) else res
            if len(res) > 50:
                PROBLEMS.append(f"{where} {len(res)} inline results (max 50)")
            for r in res:
                c = r.get("input_message_content") or {}
                if c.get("parse_mode") == "HTML":
                    for e in check_html(c.get("message_text", "")):
                        PROBLEMS.append(f"{where} inline result: {e}")
                for e in check_markup(r.get("reply_markup")):
                    PROBLEMS.append(f"{where} inline result: {e}")
        if api == "answerCallbackQuery" and len(params.get("text") or "") > 200:
            PROBLEMS.append(f"{where} popup over 200 characters")
        if api == "getMe":
            result = {"id": 777, "is_bot": True, "first_name": "Deals", "username": "MobileDealsEG_bot",
                      "can_join_groups": True, "can_read_all_group_messages": False, "supports_inline_queries": True}
        elif api.startswith(("send", "edit")):
            _msg_id[0] += 1
            chat = params.get("chat_id", 1)
            result = {"message_id": _msg_id[0], "date": int(time.time()), "chat": {"id": int(chat), "type": "private"},
                      "text": params.get("text", "")}
        else:
            result = True
        return 200, json.dumps({"ok": True, "result": result}).encode()


# ---------- the inputs ----------
USER = 990001


def message(text, chat=USER, chat_type="private"):
    ents = []
    m = re.match(r"/\w+(@\w+)?", text)
    if m:
        ents = [{"type": "bot_command", "offset": 0, "length": len(m.group())}]
    return {"update_id": random.randint(1, 10**9), "message": {
        "message_id": random.randint(1, 10**6), "date": int(time.time()),
        "chat": {"id": chat, "type": chat_type, **({"title": "g"} if chat_type != "private" else {"first_name": "F"})},
        "from": {"id": chat if chat > 0 else USER, "is_bot": False, "first_name": "F"},
        "text": text, "entities": ents}}


def button(data, chat=USER):
    return {"update_id": random.randint(1, 10**9), "callback_query": {
        "id": str(random.randint(1, 10**9)), "chat_instance": "ci", "data": data,
        "from": {"id": chat, "is_bot": False, "first_name": "F"},
        "message": {"message_id": 5, "date": int(time.time()), "chat": {"id": chat, "type": "private"}, "text": "x"}}}


def inline(query):
    return {"update_id": random.randint(1, 10**9), "inline_query": {
        "id": str(random.randint(1, 10**9)), "query": query, "offset": "",
        "from": {"id": USER, "is_bot": False, "first_name": "F"}}}


PRODUCTS = ["A57", "a57", "S26", "S26 Ultra", "s26 الترا", "سامسونج A37", "ايفون 17 برو ماكس", "iphone 17 pro max",
            "شاومي 15", "ريدمي نوت 15", "Redmi Note 15 Pro", "اوبو رينو", "ريلمي", "انفنكس", "هواوي", "نوكيا",
            "ثلاجة توشيبا", "غسالة", "تكييف شارب 1.5 حصان", "قلاية هوائية", "لابتوب", "لابتوب ديل i7", "شاشة 55",
            "بلايستيشن 5", "ps5", "airpods", "سماعة", "باور بانك", "كيبورد", "مكنسة", "ماكينة حلاقة", "بامبرز",
            "زيت", "شاي", "ارز", "كيلو لحمة", "tv", "ساعة ذكية", "تابلت", "ايباد", "galaxy tab s10", "Z Fold 7",
            "flip 7", "S25 FE", "A17", "A06", "M56"]
WEIRD = ["", " ", "؟", "?", ".", "..", "...", "😀", "🔥🔥🔥", "a", "ab", "١٢٣", "٥٠٠٠", "0", "-1", "1e9", "NaN",
         "inf", "None", "null", "undefined", "<b>", "</b>", "<script>alert(1)</script>", "&amp;", "&", "<", ">",
         "a<b", "x & y", "' OR 1=1 --", "%", "%%", "_", "*", ".*", "(", ")", "[", "\\", "\\n", "$(rm -rf /)",
         "‏‎A57‏", "A57\u200b", "\u200f\u200e", "ـــــ", "ًٌٍَُِّ", "a" * 300, "سامسونج " * 80, "x" * 4000,
         "🇪🇬" * 50, "\u0000", "\ufeff", "#", "@", "@MobileDealsEG_bot", "/", "//", "/notacommand", "/start@other_bot",
         "اهلا", "السلام عليكم", "شكرا", "بكام", "بكام؟", "ارخص", "عايز موبايل", "عايز حاجة", "help", "مساعدة"]
BUDGET = ["موبايل تحت 15000", "موبايل تحت 15 الف", "سامسونج تحت ١٥٠٠٠", "لابتوب من 20 لـ 30 ألف", "من 30 لـ 20 الف",
          "ثلاجة في حدود 25 الف", "تحت 0", "تحت -5", "تحت 999999999", "تحت 1", "موبايل تحت 1 جنيه", "تحت 15k",
          "موبايل ب 10000", "موبايل بـ 10 آلاف", "عندي 8000", "معايا ٧ الاف", "ميزانيتي 12000"]
MONTHLY = ["موبايل قسطه 1500 في الشهر", "قسط 1000", "قسط 0", "قسط -100", "قسط 99999999", "بقسط 2 الف",
           "A57 تقسيط", "تقسيط", "تقسيط بدون فوايد", "S26 تقسيط 24 شهر", "١٥٠٠ في الشهر", "قسطها 500"]
OFFER = ["S26 بـ 45000 كويس؟", "A57 ب 17000 كويس", "a57 ب ١٧٠٠٠ كويس؟", "S26 بـ 0 كويس؟", "S26 بـ 999999999 كويس؟",
         "ايفون 17 بـ 95 الف غالي؟", "المحل عارض عليا A37 بـ 26000", "التاجر بيبيع ريدمي ب 9000 ينفع اخده؟",
         "بـ 45000 كويس؟", "كويس؟", "حاجة مش موجودة خالص بـ 5000 كويس؟", "S26 256GB بـ 50 الف كويس؟",
         "S26 بـ 45000 جنيه 5000 mAh كويس؟", "زيت بـ 5000 كويس؟"]
COMPARE = ["قارن S26 FE و A57", "قارن A57 و A37", "قارن", "قارن A57", "قارن A57 و", "قارن و", "قارن x و y",
           "قارنلي بين ايفون 17 و S26", "compare s26 vs iphone 17", "قارن A57 و A57", "قارن 😀 و 🔥",
           "قارن " + "A57 و " * 20 + "S26"]
LINKS = ["https://www.amazon.eg/dp/B0DXXXXXXX", "https://www.jumia.com.eg/samsung-a57.html",
         "https://www.noon.com/egypt-ar/x/p/", "https://btech.com/ar/x.html", "https://example.com/x",
         "http://", "https://", "https://www.amazon.eg/s?k=a57", "javascript:alert(1)", "www.jumia.com.eg",
         "https://pricena.com/ar/product/x", "https://t.me/x", "خد ده https://www.jumia.com.eg/x.html 15000",
         "https://www.amazon.eg/dp/B0DXXXXXXX 0", "https://www.amazon.eg/dp/B0DXXXXXXX -5",
         "https://www.amazon.eg/dp/B0DXXXXXXX ١٥٠٠٠", "https://a.b/" + "x" * 3000]
COMMANDS = ["start", "help", "top", "week", "drops", "upgrade", "new", "night", "bank", "taqseet", "index", "fake",
            "rank", "trending", "app", "compare", "coupons", "status", "list", "stores", "drop", "pause", "resume",
            "price", "search", "s", "watch", "follow", "scope", "health", "track"]
ARGS = ["", "A57", "موبايلات", "لابتوب", "كله", "تلفزيونات", "xyz", "0", "-1", "100", "5", "15", "999", "abc",
        "😀", "<b>", "A57 15000", "A57 0", "A57 -5", "A57 ١٥٠٠٠", "ايفون 17 برو 45000", "on", "off", "all",
        "mobiles", "a" * 500, "https://www.jumia.com.eg/x.html", "m_1", "m_999999999_10", "m_abc_7", "m_"]
CALLBACKS = ["help:all", "tw:", "tw:jumia:x", "hist:", "hist:nope", "hist:jumia:zzz", "rmw:", "rmw:nope", "rmk:",
             "rmk:abc", "rmk:-1", "rmk:999999", "zzz", "", ":", "::", "a" * 64, "bank:", "bank:cib", "bank:nope",
             "night:on", "night:off", "night:", "scope:all", "scope:mobiles", "scope:x", "store:amazon",
             "store:nope", "drop:5", "drop:abc", "drop:-1", "q:", "q:zzz", "w:", "w:zzz", "m:", "m:zzz", "top:",
             "top:موبايلات", "top:zzz", "page:1", "page:-1", "page:abc", "new:", "upg:", "upg:zzz"]


# what a sensible answer says (the first message the bot sends back)
EXPECT = {
    "اهلا": "أهلاً بيك", "السلام عليكم": "أهلاً بيك", "شكرا": "العفو", "مساعدة": "اكتب اسم أي حاجة",
    "help": "اكتب اسم أي حاجة", "بكام": "اكتب اسم الحاجة", "بكام؟": "اكتب اسم الحاجة", "-1": "اكتب اسم الحاجة",
    "١٢٣": "اكتب اسم الحاجة", "تحت 0": "قولي نوع الحاجة", "تحت -5": "قولي نوع الحاجة", "قسط 0": "تقسطه",
    "عايز موبايل": "ميزانيتك", "زيت بـ 5000 كويس؟": "منتج تاني", "قارن A57 و A57": "نفس الحاجة",
    "/top xyz": "xyz", "/notacommand": "مش عارف الأمر", "x" * 4000: "طويلة", "بكام A57؟": "A57",
    "سعر ثلاجة توشيبا": "ثلاجة", "A57": "A57", "S26 بـ 45000 كويس؟": "عارضين عليك",
}


def forged_buttons() -> list[str]:
    """Every button kind the bot knows (read from its code), each with junk after the colon."""
    src = (ROOT / "pricebot" / "bot.py").read_text(encoding="utf-8")
    kinds = sorted(set(re.findall(r'action == "(\w+)"', src)) | set(re.findall(r'action in \(([^)]*)\)', src)))
    kinds = sorted({k.strip(' "\'') for x in kinds for k in x.split(",") if k.strip(' "\'')})
    junk = ["", "x", "0", "-1", "999999999", "abc", "😀", "a:b:c", "<b>", "%", "jumia:zzz", "1.5"]
    return [f"{k}:{j}" for k in kinds for j in junk]


def build_inputs(bot_callbacks: list[str]) -> list[tuple[str, dict]]:
    ins = []
    for c in COMMANDS:
        for a in ARGS:
            t = f"/{c} {a}".strip()
            ins.append((t, message(t)))
    for t in PRODUCTS + WEIRD + BUDGET + MONTHLY + OFFER + COMPARE + LINKS + ["بكام A57؟", "سعر ثلاجة توشيبا"]:
        if t:
            ins.append((t, message(t)))
    for t in PRODUCTS[:10] + BUDGET[:4] + OFFER[:3] + COMPARE[:2]:          # the same in a group
        ins.append((f"[group] {t}", message(t, chat=-100123, chat_type="supergroup")))
    for d in CALLBACKS + forged_buttons() + bot_callbacks:
        ins.append((f"[button] {d}", button(d)))
    for q in ["", "a", "A57", "s26 ultra", "ثلاجة", "😀", "<b>", "x" * 250, "تحت 15000", "قارن A57 و A37"]:
        ins.append((f"[inline] {q}", inline(q)))
    return ins


async def main():
    random.seed(1)
    from pricebot import bot as botmod
    from telegram.ext import Application as RealApp

    class _App:
        @staticmethod
        def builder():
            return RealApp.builder().request(FakeTelegram()).get_updates_request(FakeTelegram())

    botmod.Application = _App
    from pricebot.config import Config
    pb = botmod.PriceBot(Config())
    errors = []

    async def collect(update, c):
        errors.append((CURRENT["input"], c.error))

    pb.app.add_error_handler(collect)
    await pb.app.initialize()
    await asyncio.to_thread(pb.scanner.deals_for_app)   # what the app export does after every crawl

    async def run(label, raw):
        CURRENT["input"] = label
        n = len(SENT)
        t0 = time.time()
        try:
            await asyncio.wait_for(pb.app.process_update(Update.de_json(raw, pb.app.bot)), 60)
        except asyncio.TimeoutError:
            PROBLEMS.append(f"[{label[:80]!r}] took over 60 s")
        except Exception as e:  # noqa: BLE001
            errors.append((label, e))
        took = time.time() - t0
        TIMES.append((took, label))
        if pb.db.con.in_transaction:             # the crawl process can't save a price until somebody commits
            PROBLEMS.append(f"[{label[:80]!r}] left the database locked")
            pb.db.con.commit()
        if took > 8:
            PROBLEMS.append(f"[{label[:80]!r}] slow: {took:.1f}s")
        return SENT[n:]

    # pass 1: everything; remember every button the bot offered and press those too (pass 2)
    offered = set()
    inputs = build_inputs([])
    part, of = map(int, os.environ.get("PART", "0/1").split("/"))   # PART=0/3, 1/3, 2/3: side by side, each its own DB
    inputs = inputs[part::of]
    silent = []
    for label, raw in inputs:
        out = await run(label, raw)
        msg = raw.get("message") or {}
        if msg.get("chat", {}).get("type") == "private" and not any(a.startswith("send") for a, _ in out):
            silent.append((label, 0))            # a private message that gets no answer at all
        if label in EXPECT and msg.get("chat", {}).get("type") == "private":
            first = next((p.get("text") or "" for a, p in out if a == "sendMessage"), "")
            if EXPECT[label] not in first:
                PROBLEMS.append(f"[{label[:40]!r}] expected «{EXPECT[label]}» in: {first[:160]!r}")
        for api, params in out:
            rm = params.get("reply_markup")
            rm = json.loads(rm) if isinstance(rm, str) else (rm or {})
            for row in rm.get("inline_keyboard", []):
                for b in row:
                    if "callback_data" in b:
                        offered.add(b["callback_data"])
    for d in sorted(offered):
        await run(f"[offered button] {d}", button(d))
    total = len(inputs) + len(offered)

    replies = [s for s in SENT if s[0] in ("sendMessage", "sendPhoto")]
    for label, n in silent:
        PROBLEMS.append(f"[{label[:80]!r}] no answer at all")
    # a crawl that finds 8 deals for one person: one message now, the rest wait their turn
    from pricebot.deals import analyze
    from pricebot.stores import Product
    picks = pb.db.con.execute("SELECT * FROM products WHERE last_seen>? AND image IS NOT NULL ORDER BY random() LIMIT 8",
                              (int(time.time()) - 86400,)).fetchall()
    CURRENT["input"] = "[burst of 8 deals]"
    n0 = len(SENT)
    for r in picks:
        prod = Product(r["store"], r["sku"], r["title"], r["last_price"], r["url"], image=r["image"],
                       category=r["category"])
        await pb.send_deal(USER + 7, prod, analyze(pb.db, prod), "📉 نزل")
    burst = [a for a, _ in SENT[n0:] if a in ("sendMessage", "sendPhoto")]
    if len(burst) != 1 or pb.db.outbox_count(USER + 7) != len(picks) - 1:
        PROBLEMS.append(f"burst of {len(picks)} deals: {len(burst)} sent at once, {pb.db.outbox_count(USER + 7)} waiting")
    pb._next_alert_at[str(USER + 7)] = 0
    await pb.drain_outbox()                       # the next one, when its turn comes (checked by FakeTelegram)
    # /top a second time must come from memory
    t0 = time.time()
    await run("/top (again)", message("/top"))
    if time.time() - t0 > 2:
        PROBLEMS.append(f"/top again took {time.time() - t0:.1f}s: not remembered")
    print(f"inputs: {total} (+{len(offered)} buttons the bot offered) · telegram calls: {len(SENT)} · "
          f"messages: {len(replies)} · store requests attempted (blocked): {len(STORE_REQUESTS)}")
    for label, e in errors:
        tb = "".join(traceback.format_exception(type(e), e, e.__traceback__)[-3:])
        print(f"\n💥 {label[:100]!r}: {type(e).__name__}: {e}\n{tb}")
    for p in dict.fromkeys(PROBLEMS):
        print("⚠️", p[:300])
    print("slowest:", " · ".join(f"{lbl[:30]} {t:.1f}s" for t, lbl in sorted(TIMES, reverse=True)[:8]))
    print(f"\nRESULT: {len(errors)} crashes, {len(set(PROBLEMS))} problems")
    await pb.app.shutdown()
    return 1 if errors or PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
