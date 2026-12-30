"""Automatic crawling and alerting. Telegram-agnostic.

Every CRAWL_MINUTES the scanner walks the configured listings (all phones on
Jumia, Samsung phones, flash sales, phone searches on Amazon), records every
price, and alerts users about phones whose price dropped well below what we
have been seeing.
"""
from __future__ import annotations

import json
import asyncio
import logging
import re
import time

import httpx
from typing import Awaitable, Callable

from .config import Config
from .db import DB
from .links import BANK_ONLY
from .deals import DealInfo, analyze
from .stores import Product, Store, StoreBlocked, StoreUnavailable
from .verify import product_key

log = logging.getLogger(__name__)

# notify(chat_id, product, deal_info, reason)
Notify = Callable[[int | str, Product, DealInfo, str], Awaitable[None]]

COUPON_DIGEST_EVERY = 24 * 3600   # resend the same coupon list at most once a day
MAX_ALERTS_PER_RUN = 8   # per user, strongest first: a big sale day must not flood the chat
OTHER_PER_RUN, OTHER_PER_DAY = 3, 8   # of them, things that are not phones: the best few, not every lamp and dress
# sections where most things are small or seasonal: only a big saving is news
SMALL_THINGS = frozenset({"ملابس وأحذية", "رياضة وألعاب أطفال", "تجميل وعناية", "عناية شخصية", "سوبرماركت ومنظفات",
                          "أدوات منزلية ومفروشات", "إكسسوارات موبايل", "عربيات وموتوسيكلات", "ألعاب وبلايستيشن", "أخرى"})
# what people wait months to buy: a hot deal is about one of these or a phone
BIG_THINGS = frozenset({"لابتوب وكمبيوتر", "تابلت", "تلفزيونات", "ثلاجات وديب فريزر", "غسالات", "تكييفات ومراوح",
                        "بوتاجازات وأفران", "ساعات ذكية", "سماعات وصوتيات", "كاميرات", "مكانس وتنظيف", "أجهزة مطبخ صغيرة"})
DEAD_FOR = 30 * 86400          # a page that answered 404 is skipped this long, then tried again


def interleave(main: list, deep: list) -> list:
    """Alternate the main sections with the long tail, so the big sections come round again
    every few hundred steps while the long tail still gets covered: m1 d1 m2 d2 ... (main repeats)."""
    if not main or not deep:
        return main or deep
    if len(deep) <= len(main):
        return main + deep
    return [x for i, d in enumerate(deep) for x in (main[i % len(main)], d)]


class Scanner:
    offline = False          # True on a backup server that can only reach Telegram: links are answered from memory

    def __init__(self, cfg: Config, db: DB, stores: dict[str, Store], notify: Notify):
        self.cfg, self.db, self.stores, self.notify = cfg, db, stores, notify
        self.last_run: dict = {}
        self.new_codes: list[dict] = []
        self.keyword_notify = None   # set by the bot: (chat_id, keyword_row, matches, previous_best)
        self.budget_notify = None    # set by the bot: (chat_id, keyword_row, budget, row, price_before, n_stores)
        self.monthly_notify = None   # set by the bot: (chat_id, keyword_row, monthly, row, months)
        self.model_notify = None     # set by the bot: (chat_id, model_watch_row, cheapest_row)
        self.quiet = False           # a cloud test run while the laptop is on: record prices, send nothing
        for name, store in stores.items():   # a store that told us to stop stays paused, saved the moment it says so
            if not hasattr(store, "blocked_until"):
                continue
            store.blocked_until = max(store.blocked_until, float(db.meta_get(f"blocked:{name}", "0") or 0))
            store.block_streak = int(db.meta_get(f"blockstreak:{name}", "0") or 0)
            store.on_block = self._saver(name)
        self.store_runs: dict = {}   # name -> health.StoreRun for the current crawl
        self.health_messages: list[str] = []

    def store_for_url(self, url: str) -> Store | None:
        return next((s for s in self.stores.values() if s.owns(url)), None)

    async def _alert(self, chat_id, p: Product, d: DealInfo, reason: str = "") -> bool:
        if self.quiet or not self.db.should_alert(chat_id, p.key, p.best_price):
            return False
        try:
            await self.notify(chat_id, p, d, reason)
            self.db.mark_alert(chat_id, p.key, p.best_price)
            return True
        except Exception:
            log.exception("notify failed for %s", chat_id)
            return False

    # ---------- deciding ----------
    def threshold(self, base: float, p: Product) -> float:
        fav = (p.brand or "").lower() in self.cfg.favorite_brands
        return base - self.cfg.favorite_bonus if fav else base

    def reason_for(self, p: Product, d: DealInfo, min_drop: float, allow_new: bool = True) -> str | None:
        """Why this product deserves an alert at this user's level, or None."""
        if p.category != "mobiles":
            return self.reason_other(p, d, min_drop)
        thr = self.threshold(min_drop, p)
        star = "⭐ " if (p.brand or "").lower() in self.cfg.favorite_brands else ""
        if d.is_deal(thr) and not self.hollow(p, d):
            if d.drop_with_coupon >= thr and d.drop_with_coupon > max(d.drop_vs_avg, d.drop_vs_prev):
                return f"{star}🎟️ بالكوبون أرخص بـ <b>{d.drop_with_coupon:.0f}%</b>"
            return f"{star}📉 سعره نزل <b>{max(d.drop_vs_avg, d.drop_vs_prev):.0f}%</b> نزول حقيقي"
        low = self.market_low(p, d, min_drop)
        if low:
            return star + low
        if allow_new and d.vs_others is not None and d.vs_others >= thr + 5:
            return f"{star}🏷️ أرخص من باقي المتاجر بـ <b>{d.vs_others:.0f}%</b>"   # the pounds: the line under it
        if not d.has_history and allow_new:
            if d.claimed_discount >= max(self.cfg.new_item_min_claimed, thr) and d.claim_verified:
                return f"{star}🆕 خصم كبير واتأكدنا منه من باقي المتاجر"
            if p.coupon_price and (p.price - p.coupon_price) / p.price * 100 >= thr:
                return f"{star}🎟️ كوبون خصم"
        return None

    @staticmethod
    def saved(price: float, pct: float) -> float:
        """The pounds behind a percentage: 7% off that leaves 50,000 saved 3,760."""
        return price * pct / (100 - pct) if 0 < pct < 100 else 0.0

    def hollow(self, p: Product, d: DealInfo) -> bool:
        """A fall that is no deal: another store sells it for less, or only the old price was odd (a seller's 179,500
        for a phone that costs 113,000 everywhere)."""
        if d.others and d.vs_others is not None:
            return d.vs_others <= -3 or d.best_drop > max(d.vs_others, 0.0) + 25
        if d.best_drop > (60 if p.category == "mobiles" else 70) or p.best_price > (d.all_time_low or 0) * 1.01:
            return True                          # nobody to compare with: a wrong price corrected, or cheaper last week
        row = self.db.product(p.key)
        if p.category == "mobiles" and row is not None and re.search(r"\|0(\||$)", row["model_key"] or ""):
            low = self.db.family_low(row["model_key"], p.store)     # "Galaxy A06", no storage: today's price may be the
            return low is None or p.price > low * 0.97              # 64 GB one's and yesterday's the 128 GB one's
        words = p.title.split()
        return (p.category != "mobiles" and p.store in ("noon", "amazon") and len(words) < 4
                and not any(len(w) >= 4 and any(c.isdigit() for c in w) for w in words))     # "LG UltraGear": which one?

    def market_low(self, p: Product, d: DealInfo, min_drop: float) -> str | None:
        """The lowest price we ever saw for it, and no other store sells it for less. Phones seldom fall 20%: from 16
        to 24 December that rule let 5 of 33 such moments through (an iPhone 17 that lost 19,100 pounds and a Galaxy
        S26 that lost 4,300 were not among them), and a TV fell from 29,999 to 23,499 unsaid. Two dearer stores prove
        it as well as days of history would: most of those moments came before the third reading."""
        phone, stores = p.category == "mobiles", len({o[0] for o in d.others or []})
        if (not d.is_all_time_low or d.tax == "unpaid" or not stores or d.vs_others is None or d.vs_others < 0
                or not (d.has_history or stores >= 2)
                or not phone and (p.category in SMALL_THINGS or d.others_from_listing)):
            return None
        drop = max(d.drop_vs_avg, d.drop_vs_prev)
        fav = (p.brand or "").lower() in self.cfg.favorite_brands
        need = max(4.0, min(16.0, min_drop * 0.35) - (2 if fav else 0))        # 20% asked for: 7%, Samsung 5%
        if not phone:
            need = max(8.0, min_drop * 0.5)                                    # and 10% for a fridge or a TV
        if drop > d.vs_others + 25:              # its old price was the odd one: only the gap to the others counts
            gap = d.cheapest_other[1] - p.price
            if d.vs_others < need or gap < (400 if phone else 700) or stores < 2:
                return None
            return f"🏆 بقى أرخص سعر في السوق: أقل من أقرب متجر بـ <b>{d.vs_others:.0f}%</b> (<b>{gap:,.0f} ج.م</b>)"
        saved = d.prev - p.price if d.prev and d.drop_vs_prev >= d.drop_vs_avg else self.saved(p.price, drop)
        if drop >= need and saved >= (400 if phone else 700) or phone and min_drop <= 25 and drop >= 4 and saved >= 2500:
            return f"🏆 نزل <b>{drop:.0f}%</b> وبقى أرخص سعر في السوق (أقل بـ <b>{saved:,.0f} ج.م</b>)"
        return None

    def reason_other(self, p: Product, d: DealInfo, min_drop: float) -> str | None:
        """Everything that is not a phone: stricter, so a big catalog doesn't flood the chat. Only a real drop against
        our own history that saves real money, or a big gap that two other stores confirm (of 347 such alerts in
        nine days 251 were gaps against one odd price: fans, straps and dolls)."""
        if p.price < self.cfg.other_min_price or d.fake_discount:
            return None
        small = p.category in SMALL_THINGS
        thr = max(min_drop, self.cfg.other_min_drop)
        if d.is_deal(max(thr, 35) if small else thr) and not self.hollow(p, d):
            drop = max(d.drop_vs_avg, d.drop_vs_prev, d.drop_with_coupon)
            if self.saved(p.price, drop) >= (400 if small else 300):
                return f"📉 سعره نزل <b>{drop:.0f}%</b> نزول حقيقي"
        low = self.market_low(p, d, min_drop)
        if low:
            return low
        if (not small and d.vs_others is not None and d.vs_others >= thr + 5 and not d.others_from_listing
                and len({o[0] for o in d.others or []}) >= 2 and self.saved(p.price, d.vs_others) >= 1000):
            return f"🏷️ أرخص من باقي المتاجر بـ <b>{d.vs_others:.0f}%</b>"
        return None

    def worth(self, p: Product, d: DealInfo) -> float:
        """What goes out first: phones, then the favourite brand, then the bigger saving (in percent and in pounds)."""
        seen = d.has_history or len({o[0] for o in d.others or []}) >= 2
        drop = d.best_drop if seen else min(d.claimed_discount, 40)
        gap = max(0.0, d.vs_others or 0.0)
        return round(max(drop, gap) + min(self.saved(p.price, min(max(drop, gap), 70)) / 250, 20)
                     + (25 if p.category == "mobiles" else 0)
                     + (10 if (p.brand or "").lower() in self.cfg.favorite_brands else 0), 1)

    async def handle(self, p: Product, d: DealInfo, users, sent_to: dict, allow_new: bool) -> int:
        sent = 0
        shouts = self.hot(p, d) if allow_new else None
        for u in users:
            chat = u["chat_id"]
            if p.store not in u["stores"].split(",") or sent_to.get(chat, 0) >= MAX_ALERTS_PER_RUN:
                continue
            other = p.category != "mobiles"
            if other and (u["scope"] if "scope" in u.keys() else "all") != "all":
                continue
            reason = self.reason_for(p, d, u["min_drop"], allow_new)
            shout = shouts and (u["min_drop"] < 40 or self.saving_pct(p, d) >= u["min_drop"]) and self.hot_left(chat)
            if not (reason or shout):
                continue
            if shout:
                reason = shouts
            elif other and sent_to.setdefault((chat, "other"), max(0, self.db.others_sent(chat) - OTHER_PER_DAY
                                                                 + OTHER_PER_RUN)) >= OTHER_PER_RUN:
                continue
            if not other and self.db.told_of_model(chat, p.key, p.best_price):
                continue                         # the same phone in another colour, at no better price
            if await self._alert(chat, p, d, reason):
                sent_to[chat] = sent_to.get(chat, 0) + 1
                if shout:
                    self.hot_sent(chat)
                elif other:
                    sent_to[(chat, "other")] += 1
                sent += 1
        await self.to_channel(p, d, allow_new, shouts)
        return sent

    CHANNEL_PER_DAY = 15      # a channel that never stops is muted

    async def to_channel(self, p: Product, d: DealInfo, allow_new: bool, shouts: str | None = None) -> bool:
        """The public channel: only what everybody understands (phones and the big things people wait to buy), by the
        same checks as a user's own alerts, and a few a day."""
        chat = self.cfg.channel_id
        if not chat or not (p.category == "mobiles" or p.category in BIG_THINGS) or d.tax == "unpaid":
            return False
        reason = shouts or self.reason_for(p, d, self.cfg.channel_min_drop, allow_new)
        if not reason or self.db.told_of_model(chat, p.key, p.best_price) or self.db.sent_count(chat) >= self.CHANNEL_PER_DAY:
            return False
        return await self._alert(chat, p, d, reason)

    # ---------- crawling ----------
    async def _crawl_and_save(self, store: Store, always, rotation, budget, seen: set[str]) -> list[Product]:
        """Crawl one store and save what it found right away: a crawl cut short (restart, laptop off) keeps the
        stores that finished, and the rotation cursor never runs ahead of what was saved."""
        kept = []
        found = await self._crawl_store(store, always, rotation, budget)
        if store.name == "noon":
            found += self.amazon_from_pricena(found)
        for p in found:
            if p.key in seen:
                continue
            seen.add(p.key)
            if not p.in_stock:                    # "غير متوفر": never an offer, a deal or a price to compare
                self.db.mark_out_of_stock(p)
                continue
            self._apply_code(p)
            self.db.record(p)
            kept.append(p)
        return kept

    PRICENA_AMAZON = ("amazon eg", "amazon", "amazon.eg")

    def amazon_from_pricena(self, products: list[Product]) -> list[Product]:
        """While Amazon refuses us, its prices as Pricena lists them (a public comparison site we already read),
        linked to the Pricena page. Amazon itself is not asked anything."""
        amazon = self.stores.get("amazon")
        if amazon is None or not getattr(amazon, "blocked", False):
            return []
        out = []
        for p in products:
            price = next((pr for name, pr in (p.peers or []) if name.strip().lower() in self.PRICENA_AMAZON), None)
            if price:
                out.append(Product(store="amazon", sku=f"pz-{p.sku}", title=p.title, price=price, url=p.url,
                                   image=p.image, brand=p.brand, category=p.category))
        if out:
            log.info("Amazon.eg is paused: %d of its prices from Pricena", len(out))
        return out

    def retire_pricena_amazon(self) -> None:
        """Amazon answers again: its own pages win, the Pricena copies stop counting as current offers."""
        cur = self.db.con.execute("UPDATE products SET last_seen = MIN(last_seen, ?) WHERE key LIKE 'amazon:pz-%' "
                                  "AND last_seen > ?", (int(time.time()) - 3 * 86400, int(time.time()) - 3 * 86400))
        self.db.con.commit()
        if cur.rowcount:
            log.info("Amazon.eg answers again: %d Pricena copies retired", cur.rowcount)

    def _apply_code(self, p: Product) -> None:
        if p.coupon and "الكود" not in p.coupon:
            code, cap = self.code_info(p.store, p.coupon)
            if code:
                limit = f" (أقصى توفير {cap:,.0f} ج.م)" if cap else ""
                p.coupon = f"{p.coupon}{limit} — الكود: {code}"
                pct = re.search(r"(\d+)\s*%", p.coupon)
                if cap and pct:   # real saving = percent of price, but never above the cap
                    p.coupon_price = round(p.price - min(p.price * int(pct.group(1)) / 100, cap), 2)

    async def _crawl_store(self, store: Store, targets: list[tuple[str, int]],
                           rotation: list[tuple[str, int]] | None = None, budget: float = 0) -> list[Product]:
        """The store's fixed targets, then its rotation from the saved cursor until the time budget is used."""
        from .health import StoreRun
        found: list[Product] = []
        started = time.time()
        run = self.store_runs.setdefault(store.name, StoreRun())
        dead_prefix = f"dead:{store.name}:"
        dead = {k[len(dead_prefix):] for (k,) in self.db.con.execute(
            "SELECT key FROM meta WHERE key LIKE ? AND CAST(value AS INTEGER) > ?",
            (dead_prefix + "%", int(started) - DEAD_FOR))}

        async def one(target: str, pages: int) -> bool:
            if store.blocked:
                run.blocked = True
                return False
            if target in dead:
                return True                       # the page was gone last time: skip it for a while
            run.tried += 1
            try:
                got = await store.crawl(target, pages)
                found.extend(got)
                run.products += len(got)
                run.empty += not got
            except (StoreBlocked, StoreUnavailable):
                run.tried -= 1
                run.blocked = True
                return False
            except httpx.HTTPStatusError as e:
                if e.response.status_code in (404, 410):    # the store removed this category
                    run.empty += 1
                    self.db.meta_set(dead_prefix + target, int(time.time()))
                    log.info("crawl %s %s: page is gone (%d), skipping it for 30 days",
                             store.name, target, e.response.status_code)
                else:
                    run.failed += 1
                    run.last_error = f"{type(e).__name__}: {e}"
                    log.warning("crawl %s %s failed: %s", store.name, target, e)
            except Exception as e:
                run.failed += 1
                run.last_error = f"{type(e).__name__}: {e}"
                log.warning("crawl %s %s failed: %s", store.name, target, e)
            return True

        for target, pages in targets:
            if not await one(target, pages):
                log.info("%s paused (blocked), skipping the rest of its targets", store.label)
                return found
        if rotation and budget:
            cur_key = f"cursor:{store.name}"
            i = int(self.db.meta_get(cur_key, "0") or 0) % len(rotation)
            done = 0
            while done < len(rotation) and time.time() - started < budget:
                if not await one(*rotation[i]):
                    break
                i, done = (i + 1) % len(rotation), done + 1
            self.db.meta_set(cur_key, i)
            log.info("%s: %d rotation targets this run, next starts at %d/%d", store.label, done, i, len(rotation))
        return found

    async def refresh_codes(self) -> list[dict]:
        """Read the discount codes page once per crawl; returns codes seen for the first time."""
        from .stores.feeds import fetch_codes
        found: list[dict] = []
        try:
            n = self.db.own_noon_codes()     # saved noon products: the owner's code for the everyday 10%
            if n:
                log.info("noon: %d products now show the owner's code", n)
        except Exception as e:
            log.warning("own noon codes failed: %s", e)
        noon = self.stores.get("noon")
        if noon is not None and not noon.blocked:
            try:
                found += await fetch_codes(noon)          # Pricena: bank codes with caps (home internet only)
            except Exception as e:
                log.warning("pricena codes failed: %s", e)
        sites = self.stores.get("couponsites")
        last = float(self.db.meta_get("crawled:couponsites", "0") or 0)
        if sites is not None and time.time() - last > 3 * 3600:   # coupon sites change slowly
            try:
                found += await sites.codes()
                self.db.meta_set("crawled:couponsites", time.time())
            except Exception as e:
                log.warning("coupon sites failed: %s", e)
        dream = self.stores.get("dream2000")
        last = float(self.db.meta_get("crawled:dreampromo", "0") or 0)
        if dream is not None and not dream.blocked and time.time() - last > 6 * 3600:
            pages = [r["url"] for r in self.db.con.execute(
                "SELECT url FROM products WHERE store='dream2000' AND category='mobiles' AND last_seen>=? "
                "ORDER BY last_seen DESC LIMIT 3", (int(time.time()) - 3 * 86400,))]
            try:
                found += await dream.promo_codes(pages)       # 3 product pages, every 6 hours
                self.db.meta_set("crawled:dreampromo", time.time())
            except Exception as e:
                log.warning("dream promo failed: %s", e)
        if not found:
            return []
        had_codes = bool(self.db.codes(max_age=10**9))
        new = self.db.save_codes(found)
        return new if had_codes else []   # first run: just remember them, no flood

    async def refresh_installments(self) -> None:
        """Dream 2000, XPRS and Tradeline have one offer for the whole shop, shown on product pages only: every 6 hours, read a
        few recent phone pages and keep the plans all of them show. 2B's differ by phone: see refresh_twob_plans."""
        from . import installments
        await self.refresh_twob_plans()
        await self.refresh_jumia_plans()
        await self.refresh_shown_plans()
        for name, pages in (("dream2000", 3), ("xprs", 1), ("tradeline", 1)):
            store = self.stores.get(name)
            last = max(float(self.db.meta_get(f"{k}:inst:{name}", "0") or 0) for k in ("crawled", "asked"))
            if store is None or store.blocked or time.time() - last < 6 * 3600:
                continue
            self.db.meta_set(f"asked:inst:{name}", time.time())
            rows = self.db.con.execute(
                "SELECT url, last_price FROM products WHERE store=? AND category='mobiles' AND last_seen>=? "
                "ORDER BY last_seen DESC, last_price DESC LIMIT ?", (name, int(time.time()) - 2 * 86400, pages)).fetchall()
            common = None
            for r in rows:
                try:
                    page = await store._get(r["url"].split("?", 1)[0] if name != "dream2000" else r["url"])
                except Exception as e:
                    log.info("installments %s: %s", name, e)
                    continue
                plans = (installments.xprs_plans(page, time.time()) if name == "xprs" else
                         installments.tradeline_plans(page) if name == "tradeline" else installments.dream_plans(page))
                if plans is None:
                    log.info("installments %s: no list on the page", name)
                    continue
                common = set(plans) if common is None else common & set(plans)
            if common is not None:
                self.db.meta_set(f"crawled:inst:{name}", time.time())      # known to the other copies too
                plan = installments.best(common)
                self.db.set_store_installment(name, plan)
                log.info("installments %s: %s", name, plan)

    SHOWN_PLANS = (("vodafone", 5000, 2), ("raya", 7000, 1))      # (store, cheapest phone to open, pages)

    async def refresh_shown_plans(self) -> None:
        """Vodafone and Raya draw their plans in the browser only: every 6 hours an ordinary phone page is opened in the
        laptop's own browser and read as shown (pageview). Vodafone's cheapest and dearest phones: what both give. A
        page that doesn't show its table leaves the last reading, which counts for 3 days."""
        from . import pageview
        from .stores import raya, vodafone
        for name, least, pages in self.SHOWN_PLANS:
            store, reader = self.stores.get(name), {"vodafone": vodafone, "raya": raya}[name]
            if store is None:
                continue
            last = max(float(self.db.meta_get(f"{k}:plans:{name}", "0") or 0) for k in ("crawled", "asked"))
            if not store.blocked and pageview.browser_path() and time.time() - last >= 6 * 3600:
                self.db.meta_set(f"asked:plans:{name}", time.time())
                rows = self.db.con.execute(
                    "SELECT url, last_price FROM products WHERE store=? AND category='mobiles' AND oos_at IS NULL AND inst IS NOT NULL "
                    "AND last_price>=? AND last_seen>=? ORDER BY last_price", (name, least, int(time.time()) - 86400)).fetchall()
                common = None
                for r in ([rows[0], rows[-1]] if pages > 1 and len(rows) > 1 else rows[:1]):
                    try:
                        page = r["url"].split("?", 1)[0]         # today's prices: every version on the page
                        fresh = await (store.fetch_versions(page) if hasattr(store, "fetch_versions") else store.fetch(page))
                        prices = [p.price for p in (fresh if isinstance(fresh, list) else [fresh]) if p and p.in_stock]
                        got = await pageview.read_page(page, store.user_agent, reader.PLAN_STEPS)
                        table = reader.shown_plans(got[0] if got else None, prices) if prices else None
                    except Exception as e:
                        log.info("installments %s: %s", name, type(e).__name__)
                        table = None
                    if table is None:
                        common = None
                        break                                    # not read in full: no verdict
                    common = set(table) if common is None else common & set(table)
                if common is None:
                    log.info("installments %s: table not shown", name)
                else:
                    self.db.set_plan_table(name, sorted(common))
                    self.db.meta_set(f"crawled:plans:{name}", time.time())
                    log.info("installments %s: %s", name, sorted(common))
            store.plans_read = self.db.plan_table(name)

    JUMIA_TERMS = (("sp-valu-installments", "فاليو"), ("sp-halan", "حالًا"))     # the others there have interest or fees

    async def refresh_jumia_plans(self) -> None:
        """Jumia's terms pages, every 6 hours. A page that can't be read leaves what is known until it expires."""
        from . import installments
        store = self.stores.get("jumia")
        last = max(float(self.db.meta_get(f"{k}:inst:jumia", "0") or 0) for k in ("crawled", "asked"))
        if store is None or store.blocked or time.time() - last < 6 * 3600:
            return
        self.db.meta_set("asked:inst:jumia", time.time())
        plans = []
        for page, name in self.JUMIA_TERMS:
            try:
                html = await store._get(f"https://www.jumia.com.eg/fragment/contents/{page}/?lang=ar")
            except Exception as e:
                log.info("installments jumia: %s", type(e).__name__)
                return
            plans += installments.jumia_plan(html, name)
        self.db.meta_set("crawled:inst:jumia", time.time())
        plan = installments.best(plans)
        self.db.set_store_installment("jumia", plan)
        log.info("installments jumia: %s", plan)

    TWOB_PAGES = 20           # about two minutes a crawl: every phone (some 95) once a day

    async def refresh_twob_plans(self) -> None:
        """The plans on each 2B phone's own page. Taking what three phones had in common hid CIB's 18 months from a
        phone that has them, because one of the three had no CIB."""
        from . import installments
        store = self.stores.get("twob")
        if store is None or store.blocked or not hasattr(store, "parse_product"):
            return
        done = 0
        for r in self.db.pages_to_read("twob", limit=self.TWOB_PAGES):
            url = r["url"].split("?", 1)[0]
            try:
                page = await store._get(url)
            except Exception as e:
                log.info("installments twob: %s", type(e).__name__)
                if store.blocked:
                    break
                continue
            p = store.parse_product(page, url)
            if p is None or "data-bnpl-data" not in page:
                continue                           # not the page we know: no verdict from it
            self.db.set_page_installment(r, installments.best(installments.twob_plans(page, p.price)))
            done += 1
        if done:
            log.info("installments twob: %d phone pages read", done)

    def code_info(self, store: str, coupon_text: str):
        """-> (code, max discount in EGP or None) for the current code matching this coupon."""
        import re
        m = re.search(r"(\d+)\s*%", coupon_text or "")
        for c in self.db.codes():
            if c["store"] == store and not BANK_ONLY.search(c["details"]) and (
                    m is None or re.search(rf"\b{m.group(1)}\s*%", c["details"])):
                from .messages import code_cap
                return c["code"], code_cap(c["details"])
        return None, None

    def code_for(self, store: str, coupon_text: str) -> str | None:
        """'كوبون من نون: خصم 10%' -> 'OM30' when a current code of that store gives that percent."""
        import re
        m = re.search(r"(\d+)\s*%", coupon_text or "")
        for c in self.db.codes():
            if c["store"] == store and not BANK_ONLY.search(c["details"]) and (
                    m is None or re.search(rf"\b{m.group(1)}\s*%", c["details"])):
                return c["code"]
        return None

    def _saver(self, name: str):
        def save(until: float, streak: int) -> None:
            self.db.meta_set(f"blocked:{name}", until)
            self.db.meta_set(f"blockstreak:{name}", streak)
        return save

    # Vodafone and Orange read a share of their phones each crawl. The place lived in memory only, so every cloud run
    # (a new process) read all of them again: 5-10 of its 11 minutes, and the rest of those stores never got a turn.
    PHONES_FRESH = 3 * 3600

    def _load_phone_cursors(self, now: float) -> None:
        for name, store in self.stores.items():
            if hasattr(store, "_phone_cursor") and not getattr(store, "_read_all", False) \
                    and now - float(self.db.meta_get(f"phonesread:{name}", "0") or 0) < self.PHONES_FRESH:
                store._read_all = True             # read lately by the process before this one: go on from there
                store._phone_cursor = int(self.db.meta_get(f"phonecursor:{name}", "0") or 0)

    def _save_phone_cursors(self, now: float) -> None:
        for name, store in self.stores.items():
            run = self.store_runs.get(name)
            if hasattr(store, "_phone_cursor") and getattr(store, "_read_all", False) and run and run.products:
                self.db.meta_set(f"phonecursor:{name}", store._phone_cursor)
                self.db.meta_set(f"phonesread:{name}", now)

    async def crawl_all(self) -> dict:
        started = time.time()
        self.store_runs = {}
        for name, store in self.stores.items():    # a store that told us to stop stays paused across restarts
            store.blocked_until = max(store.blocked_until, float(self.db.meta_get(f"blocked:{name}", "0") or 0))
        self.new_codes = await self.refresh_codes()
        await self.refresh_installments()
        self._load_phone_cursors(started)
        from .stores.dream2000 import Dream2000, slow_start
        slow_start(max((float(self.db.meta_get(f"asked:{n}", "0") or 0) for n, s in self.stores.items()
                        if isinstance(s, Dream2000)), default=0.0))
        jobs = []
        seen: set[str] = set()
        for name, store in self.stores.items():
            plan = self.cfg.plan.get(name)
            if plan is None:
                continue
            gap = getattr(store, "min_interval", 0)
            if gap and not store.blocked:
                # "crawled:" tells the other copies of the bot too that they needn't read this store: written below, once
                # it gave us its products. It used to be written here, so a store that refused one copy went unread by all
                if started - max(float(self.db.meta_get(f"{k}:{name}", "0") or 0) for k in ("crawled", "asked")) < gap:
                    continue   # read recently enough
                self.db.meta_set(f"asked:{name}", started)         # ours alone
            rotation = list(plan.get("rotate", []))
            if not store.blocked:
                try:
                    rotation = interleave(rotation, await store.plan())
                except Exception as e:
                    log.warning("plan %s failed: %s", name, e)
            budget = self.cfg.store_budget * getattr(store, "budget_factor", 1)
            always = list(plan.get("always", []))
            if not store.blocked and hasattr(store, "priority"):
                always += store.priority()            # e.g. Dream 2000's phones, before the long rotation
            jobs.append(self._crawl_and_save(store, always, rotation, budget, seen))
        # the very first crawl only builds history: no "new item" alerts from an empty database
        warm = self.db.stats()["points"] > 0
        results = await asyncio.gather(*jobs)
        for name, run in self.store_runs.items():
            if run.products and getattr(self.stores.get(name), "min_interval", 0):
                self.db.meta_set(f"crawled:{name}", started)
        self._save_phone_cursors(started)
        try:
            refreshed = await self.refresh_stale_best()
        except Exception:
            log.exception("refreshing old cheapest prices failed")
            refreshed = []
        results = [*results, refreshed]
        users = self.db.users()
        phones: list[tuple[Product, DealInfo]] = []
        counts = {"products": 0, "mobiles": 0, "alerts": 0}
        for products in results:
            for p in products:
                counts["products"] += 1
                phones.append((p, analyze(self.db, p)))
        counts["mobiles"] = sum(1 for p, _ in phones if p.category == "mobiles")
        phones.sort(key=lambda x: -self.worth(*x))
        sent_to: dict = {}
        for p, d in phones:
            counts["alerts"] += await self.handle(p, d, users, sent_to, warm)
        counts["alerts"] += await self.scan_keywords(sent_to)
        counts["alerts"] += await self.scan_model_watches()
        if time.time() - float(self.db.meta_get("pruned", "0") or 0) > 86400:
            self.db.prune()
            self.db.meta_set("pruned", time.time())
        self.new_launches = self.fresh_launches() if warm and not getattr(self, "quiet", False) else []
        from . import health
        import os
        self.health_messages = health.update(self.db, self.store_runs,
                                             {n: s.label for n, s in self.stores.items()},
                                             os.getenv("RUNNER", "laptop"))
        for name, store in self.stores.items():
            if store.blocked_until > time.time():
                self.db.meta_set(f"blocked:{name}", store.blocked_until)
        amazon_run = self.store_runs.get("amazon")
        if amazon_run is not None and amazon_run.verdict == "ok":
            self.retire_pricena_amazon()
        folder = getattr(self.cfg, "webapp_dir", "")
        try:                                      # the Mini App's data: prices only, no users
            if folder:
                from . import webexport
                await asyncio.to_thread(webexport.write, self.db, folder, self.deals_for_app)
        except Exception:
            log.exception("webapp export failed")
        counts["seconds"] = round(time.time() - started)
        counts["blocked"] = [s.label for s in self.stores.values() if s.blocked]
        self.last_run = {**counts, "at": int(time.time())}
        log.info("crawl done: %s", self.last_run)
        return self.last_run

    # Shopify stores: the whole catalogue comes from products.json every crawl, and their pages rate-limit
    # (Kimo answered 429 to a refresh right after its crawl); noon/phones7 pages are never fetched
    NO_PAGE_REFRESH = frozenset({"kimo", "tradeline", "dream2000", "alsheikh", "noon", "phones7", "btech", "xprs"})

    @staticmethod
    async def fetch_same(store, row) -> Product | None:
        """The page's price for exactly this saved product. A page can hold several versions (Orange, Vodafone,
        Mobilaty): the 256 GB price must never be written on the 512 GB one. None when it isn't there."""
        import dataclasses
        from .verify import ram_gb
        many = getattr(store, "fetch_versions", None)
        if many is not None:
            found = [p for p in await many(row["url"]) if p is not None]
        else:
            p = await store.fetch(row["url"])
            found = [p] if p is not None else []
        same = next((p for p in found if p.key == row["key"]), None)
        if same is not None or len(found) != 1:
            return same
        p = found[0]                           # one version, named differently on its page than in the listing
        if row["model_key"] and product_key(row["brand"], p.title, row["category"]) != row["model_key"]:
            return None
        a, b = ram_gb(p.title), ram_gb(row["title"])
        if a and b and a != b:
            return None
        return dataclasses.replace(p, sku=row["sku"])

    async def refresh_stale_best(self, per_store: int = 6) -> list[Product]:
        """Open the product page of each cheapest-of-its-model offer the crawl didn't reach for 6+ hours (a few
        per store per crawl, at the store's usual pace), so an old price never shows as today's cheapest."""
        by_store: dict[str, list] = {}
        for r in self.db.stale_best_offers():
            store = self.stores.get(r["store"])
            if r["store"] in self.NO_PAGE_REFRESH:
                continue
            if store is None or store.blocked or not store.owns(r["url"]):
                continue                     # e.g. an Amazon price read from Pricena: no page of our own to open
            cap = 2 if r["store"] == "amazon" else per_store     # Amazon pauses the bot easily: just a couple
            if len(by_store.setdefault(r["store"], [])) < cap:
                by_store[r["store"]].append(r)

        async def one_store(name: str, rows) -> list[Product]:
            store, out = self.stores[name], []
            for n, r in enumerate(rows):
                if store.blocked:
                    break
                if n:
                    await asyncio.sleep(getattr(store, "SHOPIFY_GAP", 0) or 4.0)   # the store's own pace
                try:
                    p = await self.fetch_same(store, r)
                except Exception as e:
                    log.info("refresh %s: %s", name, type(e).__name__)
                    continue
                if p is None:
                    continue
                if not p.in_stock:
                    self.db.mark_out_of_stock(p)
                    continue
                self.db.record(p)
                out.append(p)
            return out

        done = await asyncio.gather(*(one_store(n, rows) for n, rows in by_store.items()))
        got = [p for ps in done for p in ps]
        if by_store:
            log.info("refreshed %d of %d old cheapest prices (%s)", len(got), sum(map(len, by_store.values())),
                     ", ".join(f"{n} {len(v)}" for n, v in by_store.items()))
        return got

    def fresh_launches(self, limit: int = 3) -> list[dict]:
        """New phone models not announced yet (each once, on the laptop or the cloud)."""
        out = []
        for m in self.db.new_models():
            k = f"launch:{m['base']}"
            if self.db.meta_get(k):
                continue
            self.db.meta_set(k, int(time.time()))
            out.append(m)
            if len(out) >= limit:
                break
        return out

    # ---------- products a user tracks by link (optional) ----------
    # Shopify stores read only through their catalog feed (/products.json), never a product page or file:
    # a pasted link or a watched product is answered from what the last feed pass saw
    FEED_ONLY = frozenset({"kimo", "tradeline", "xprs"})

    def from_feed(self, store, url: str) -> Product | None:
        import re as _re
        m = _re.search(r"/products/([^/?#]+)", url)
        if not m:
            return None
        variant = _re.search(r"variant=(\d+)", url)
        row = self.db.product(f"{store.name}:{variant.group(1)}") if variant else None
        if row is None:                          # no variant in the link: the cheapest version the feed listed
            row = self.db.con.execute(
                "SELECT * FROM products WHERE store=? AND (url LIKE ? OR url LIKE ?) "
                "ORDER BY oos_at IS NOT NULL, last_price LIMIT 1",
                (store.name, f"%/products/{m.group(1)}?%", f"%/products/{m.group(1)}")).fetchone()
        if row is None:
            return None
        return Product(store=row["store"], sku=row["key"].split(":", 1)[1], title=row["title"],
                       price=row["last_price"], url=row["url"], list_price=row["last_list_price"],
                       image=row["image"], brand=row["brand"], category=row["category"],
                       in_stock=row["oos_at"] is None)

    FRESH_LINK = 2 * 3600    # a price we read this recently is still the price: no need to ask the store

    @staticmethod
    def _from_row(row) -> Product:
        return Product(store=row["store"], sku=row["key"].split(":", 1)[1], title=row["title"],
                       price=row["last_price"], url=row["url"], list_price=row["last_list_price"],
                       image=row["image"], brand=row["brand"], category=row["category"], in_stock=row["oos_at"] is None)

    def recently_seen(self, store, url: str, within: float = 0):
        """The product behind a pasted link, if a crawl read its price within FRESH_LINK (or `within` seconds)."""
        from .stores.amazon import asin_from_url
        clean = url.split("?", 1)[0].split("#", 1)[0].rstrip("/")
        row = None
        if store.name == "amazon" and (asin := asin_from_url(url)):
            row = self.db.product(f"amazon:{asin}")
        if row is None:
            row = self.db.con.execute("SELECT * FROM products WHERE url IN (?, ?) LIMIT 1", (url, clean)).fetchone()
        if row is None or not row["last_price"] or row["last_seen"] < time.time() - (within or self.FRESH_LINK):
            return None
        return row

    async def check_product(self, url: str, key: str | None = None) -> tuple[Product | None, DealInfo | None]:
        """key: a saved product (a watch). Versions of a phone share one page, so its link alone isn't enough."""
        store = self.store_for_url(url)
        if store is None:
            return None, None
        if self.offline:                         # a backup server that can't reach the stores: what we know
            row = self.db.product(key) if key else self.recently_seen(store, url, 14 * 86400)
            if row is None:
                raise StoreBlocked(f"{store.name}: this server can't open store pages")
            p = self._from_row(row)
            return p, (analyze(self.db, p) if p.in_stock else None)
        # the crawl runs in a process of its own: a store that asked it to wait is left alone here too
        store.blocked_until = max(getattr(store, "blocked_until", 0) or 0,
                                  float(self.db.meta_get(f"blocked:{store.name}", "0") or 0))
        known = self.db.product(key) if key else None
        if known is not None:
            from .links import is_made_link as made
            if made(url) or store.name in self.FEED_ONLY or known["last_seen"] >= time.time() - self.FRESH_LINK:
                p = self._from_row(known)
            else:
                p = await self.fetch_same(store, known)
                if p is None:
                    return None, None
                if not p.in_stock:
                    self.db.record_sold_out(p)
                    return p, None
                self.db.record(p)
            return p, (analyze(self.db, p) if p.in_stock else None)
        from .links import is_made_link
        if is_made_link(url):                    # a store search / noon link we made: what we know, no request
            row = self.db.con.execute("SELECT * FROM products WHERE url=? ORDER BY oos_at IS NOT NULL, last_price "
                                      "LIMIT 1", (url,)).fetchone()
            if row is None:
                return None, None
            p = self._from_row(row)
            return p, (analyze(self.db, p) if p.in_stock else None)
        row = self.recently_seen(store, url)
        if row is not None:                      # crawled a moment ago: answer now, don't ask the store again
            p = self._from_row(row)
            return p, (analyze(self.db, p) if p.in_stock else None)
        if store.name in self.FEED_ONLY:         # nothing new to record: the feed already did
            p = self.from_feed(store, url)
            return (p, analyze(self.db, p) if p is not None and p.in_stock else None)
        p = await store.fetch(url)
        if p is None:
            return None, None
        if not p.in_stock:
            self.db.record_sold_out(p)
            return p, None
        self.db.record(p)
        return p, analyze(self.db, p)

    async def scan_watches(self) -> None:
        by_key: dict[str, list] = {}
        for w in self.db.watches():
            by_key.setdefault(w["key"], []).append(w)
        users = {u["chat_id"]: u for u in self.db.users()}
        for key, ws in by_key.items():
            before = self.db.product(key)
            months_before = (self.db.installment(before) or (None, 0))[1] if before is not None else 0
            try:
                p, d = await self.check_product(ws[0]["url"], key)
            except (StoreBlocked, StoreUnavailable):
                continue
            except Exception as e:
                log.warning("watch %s failed: %s", key, e)
                continue
            if p is None:
                continue
            if not p.in_stock:
                self.db.meta_set(f"oos:{key}", "1")
                continue
            if self.db.meta_get(f"oos:{key}", "0") == "1" and d is not None and not self.quiet:
                self.db.meta_set(f"oos:{key}", "0")
                for w in ws:                      # it was sold out when they asked: tell them it's back
                    if w["chat_id"] in users:
                        await self._alert(w["chat_id"], p, d, "🔔 رجع متاح! المنتج اللي كان خلصان رجع تاني")
                continue
            if d is None:
                continue
            longer = self._longer_installment(key, months_before)
            for w in ws:
                u = users.get(w["chat_id"])
                if not u:
                    continue
                if w["target"] and p.best_price <= w["target"]:
                    await self._alert(w["chat_id"], p, d, f"🎯 وصل للسعر اللي طلبته ({w['target']:,.0f} ج.م)")
                elif d.drop_vs_prev >= 3 or d.is_deal(u["min_drop"]):
                    await self._alert(w["chat_id"], p, d, "👀 منتج بتتابعه سعره نزل")
                elif longer and not self.quiet:
                    await self._alert(w["chat_id"], p, d, longer)

    def _longer_installment(self, key: str, months_before: int) -> str | None:
        """'💳 التقسيط بدون فوايد اتمد': a watched product's 0% plan got longer (each length told once)."""
        from .installments import _months_word
        row = self.db.product(key)
        plan = self.db.installment(row) if row is not None else None
        if not plan or plan[1] <= months_before:
            return None
        if int(self.db.meta_get(f"instwatch:{key}", "0") or 0) >= plan[1]:
            return None
        self.db.meta_set(f"instwatch:{key}", plan[1])
        monthly = row["last_price"] / plan[1]
        was = f" (كان لحد {_months_word(months_before)})" if months_before else " (ماكانش عليه)"
        return (f"💳 التقسيط بدون فوايد اتمد! بقى لحد {_months_word(plan[1])}{was}: "
                f"{monthly:,.0f} ج.م في الشهر بنفس سعر الكاش")

    # ---------- best current phone deals, for /top and digests ----------
    def _current_phones(self, brand: str | None = None, section: str | None = "mobiles",
                        hours: int = 6, only_possible_deals: bool = False) -> list[Product]:
        out = []
        moved = None
        if only_possible_deals:
            # a deal needs a price that moved, a "was" price, a coupon, or the same product elsewhere; one query
            # finds the listings whose price changed, so the other ~20,000 skip the analysis entirely
            moved = {k for (k,) in self.db.con.execute("SELECT key FROM prices GROUP BY key HAVING COUNT(*)>1")}
        for r in self.db.recent(int(time.time()) - hours * 3600, section):
            if brand and (r["brand"] or "") != brand:
                continue
            if moved is not None and r["key"] not in moved and not r["model_key"] and not r["peers"] \
                    and not (r["last_list_price"] and r["last_list_price"] > r["last_price"]) \
                    and not (r["coupon_price"] and r["coupon_price"] < r["last_price"]) and not r["coupon"]:
                continue
            out.append(Product(store=r["store"], sku=r["sku"], title=r["title"], price=r["last_price"],
                               url=r["url"], list_price=r["last_list_price"], image=r["image"],
                               brand=r["brand"], category=r["category"], coupon=r["coupon"],
                               coupon_price=r["coupon_price"]))
        return out

    @staticmethod
    def proof(p: Product, d: DealInfo) -> tuple[float, str] | None:
        """How much below its real worth it is now, and what proves it, or None: "fell" (under everything it cost in the
        last month), "market" (under two other stores at least) or "coupon". What the store says it used to cost proves
        nothing, and nothing is a deal that another store sells for less."""
        near, stores = d.cheapest_other, len({o[0] for o in d.others or []})
        if near and p.best_price > near[1] * 1.01:
            return None
        found = []
        if (d.has_history and d.fell >= 5 and (d.fell <= 45 or stores) and time.time() - (d.fell_at or 0) < 7 * 86400
                and not (near and d.fell > (d.vs_others or 0) + 25)):
            found.append((d.fell, "fell"))
        if stores >= 2 and (d.vs_others or 0) >= 5 and not (d.others_from_listing and p.category != "mobiles"):
            found.append((d.vs_others, "market"))
        if p.coupon_price and p.coupon_price < p.price * 0.95:
            found.append(((p.price - p.coupon_price) / p.price * 100, "coupon"))
        return max(found) if found else None

    @classmethod
    def saving_pct(cls, p: Product, d: DealInfo) -> float:
        found = cls.proof(p, d)
        return round(found[0], 1) if found else 0.0

    HOT = "🔥 الحق! عرض جامد جدًا"           # how such an alert's reason starts
    HOT_PER_DAY = 3                          # and three hours apart: said all day long it means nothing

    def hot(self, p: Product, d: DealInfo) -> str | None:
        """The few deals worth shouting about: big, proven, a big thing, and nobody sells it for less."""
        from .verify import is_used
        found = self.proof(p, d)
        if not found or found[1] == "coupon" or d.tax == "unpaid" or is_used(p.title, p.category) or self.hollow(p, d):
            return None
        phone = p.category == "mobiles"
        if not phone and p.category not in BIG_THINGS or "استيراد" in p.title:       # "استيراد": came used from abroad
            return None
        if (phone and re.search(r"\|0(\||$)", product_key(p.brand, p.title, p.category) or "|0")
                or p.store in ("noon", "amazon") and len(p.title.split()) < 5):
            return None                      # "Dell Inspiron 5580", "Galaxy A07": which one? the price may be another's
        if d.cheapest_other and p.price > d.cheapest_other[1] * 0.95:
            return None                      # it fell to what the others ask: a normal price now
        off, how = found
        saved = (d.fell_from if how == "fell" else d.cheapest_other[1]) - p.price
        if not (off >= 10 and saved >= 1500 if phone else off >= 20 and saved >= 2000 or off >= 15 and saved >= 5000):
            return None
        return f"{self.HOT}: " + (f"خصم <b>{off:.0f}%</b>" if how == "fell" else f"أرخص بـ <b>{off:.0f}%</b> من أي متجر تاني")

    def hot_left(self, chat_id) -> bool:
        """May this chat get another one now?"""
        times = [t for t in json.loads(self.db.meta_get(f"hot:{chat_id}", "[]") or "[]") if time.time() - t < 86400]
        return len(times) < self.HOT_PER_DAY and not (times and time.time() - times[-1] < 3 * 3600)

    def hot_sent(self, chat_id) -> None:
        times = [t for t in json.loads(self.db.meta_get(f"hot:{chat_id}", "[]") or "[]") if time.time() - t < 86400]
        self.db.meta_set(f"hot:{chat_id}", json.dumps([*times, int(time.time())]))

    def why(self, p: Product, d: DealInfo) -> str:
        """One line that can be checked: what it cost and when, or where the nearest price is."""
        off, how = self.proof(p, d) or (0, "")
        if how == "fell":
            return f"📉 كان {d.fell_from:,.0f} يوم {time.strftime('%d/%m', time.localtime(d.fell_from_ts))}"
        if how == "market":
            return f"✅ أرخص من باقي المتاجر بـ {off:.0f}%"
        return f"🎟️ {p.coupon_price:,.0f} بالكوبون" if how == "coupon" else ""

    def deals_for_app(self) -> dict:
        """The proven deals for the Mini App: phones, each kind of the prices page, and a mix of every section."""
        from .webexport import TILES, is_tile
        def row(p: Product, d) -> dict:
            other = d.cheapest_other
            return {"t": p.title[:120], "s": p.store, "p": round(p.price), "u": p.url, "c": p.category or "",
                    "v": round(self.saving_pct(p, d)), "y": self.why(p, d), "x": 1 if d.tax == "unpaid" else 0,
                    "o": [other[0], round(other[1])] if other else None}
        mix = self.top_deals(limit=60, section=None)
        if "_top_scored" not in self.__dict__:       # the mix came ready from the other process
            self._top_deals(None, 60, None)
        gone = {k for (k,) in self.db.con.execute("SELECT key FROM products WHERE oos_at>=?", (int(time.time()) - 86400,))}
        out = {"phones": [row(p, d) for p, d in self.top_deals(limit=30, section="mobiles")], "all": [row(p, d) for p, d in mix]}
        for key in TILES:
            out[key] = [row(p, d) for p, d in self._top_scored
                        if p.key not in gone and is_tile(key, p.category, p.title, p.price)][:30]
        return out

    TOP_TTL = 90 * 60          # prices change only in a crawl, and every crawl refreshes it (warm_top)

    def top_deals(self, brand: str | None = None, limit: int = 10,
                  section: str | None = "mobiles") -> list[tuple[Product, DealInfo]]:
        """Remembered for 10 minutes, or until something sells out: 'everything' analyzes ~40,000 products (15 s).
        The app export after each crawl fills it, so /top usually answers at once."""
        cache = self.__dict__.setdefault("_top_cache", {})
        hit = cache.get((brand, section))
        stock = getattr(self.db, "stock_version", 0)
        if hit and time.time() - hit[0] < self.TOP_TTL and hit[1] >= limit:
            if hit[3] != stock:          # something sold out since: drop it, keep the rest (no 30 s redo)
                gone = {k for (k,) in self.db.con.execute("SELECT key FROM products WHERE oos_at>=?",
                                                          (int(hit[0]) - 1,))}
                hit = (hit[0], hit[1], [(p, d) for p, d in hit[2] if p.key not in gone], stock)
                cache[(brand, section)] = hit
            return hit[2][:limit]
        result = self._top_deals(brand, max(limit, 60), section)
        cache[(brand, section)] = (time.time(), max(limit, 60), result, stock)
        return result[:limit]

    def warm_top(self) -> int:
        """Work out /top again for everything people asked for (and phones / everything), so no one waits
        the ~30 s it takes on a big catalog. Runs in a worker thread after each crawl and at startup."""
        cache = self.__dict__.setdefault("_top_cache", {})
        keys = set(cache) | {(None, "mobiles"), (None, None)}
        for brand, section in keys:
            result = self._top_deals(brand, 60, section)
            cache[(brand, section)] = (time.time(), 60, result, getattr(self.db, "stock_version", 0))
        return len(keys)

    def _top_deals(self, brand: str | None, limit: int, section: str | None) -> list[tuple[Product, DealInfo]]:
        out = []
        hours = 6 if section == "mobiles" else 30   # other sections are refreshed by rotation, less often
        for p in self._current_phones(brand, section, hours, only_possible_deals=section is None):
            if section != "mobiles" and p.price < self.cfg.other_min_price:
                continue
            d = analyze(self.db, p)
            found = self.proof(p, d)
            if found and not (found[1] == "fell" and self.hollow(p, d)):
                if p.category == "mobiles" and found[1] == "market" and (product_key(p.brand, p.title, p.category) or "").endswith("|0"):
                    continue              # storage not written: a comparison could be with a bigger version
                out.append((found[0] + min(self.saved(p.price, min(found[0], 70)) / 250, 25), p, d))   # percent and pounds
        out.sort(key=lambda x: -x[0])
        if section is None and brand is None:
            self._top_scored = [(p, d) for _, p, d in self._once(out)]
        result, per_section = [], {}
        for _, p, d in self._once(out):
            if section is None:           # everything: a mix, not ten jackets
                sec = p.category or "أخرى"
                if per_section.get(sec, 0) >= 3:
                    continue
                per_section[sec] = per_section.get(sec, 0) + 1
            result.append((p, d))
            if len(result) >= limit:
                break
        return result

    @staticmethod
    def _once(scored: list) -> list:
        """The same thing in several colours shows up once."""
        seen, out = set(), []
        for x in scored:
            t = (x[1].store, product_key(x[1].brand, x[1].title, x[1].category) or x[1].title.rsplit("-", 1)[0].strip())
            if t not in seen:
                seen.add(t)
                out.append(x)
        return out

    # ---------- keyword watches: "تابعلي ثلاجة توشيبا 18 قدم" ----------
    def keyword_matches(self, keyword: str, stores: str | None = None) -> list:
        rows = self.db.search(keyword, max_age=2 * 86400)
        from .addons import note
        from .exact import missing
        if self.db.missing_phone(keyword, rows) or missing(keyword, rows) or note(keyword, rows, self.db).startswith("⚠"):
            return []                        # "S26 512" is watched, and only its 256 or the S26 FE is sold: not that yet
        if stores:
            allowed = stores.split(",")
            rows = [r for r in rows if r["store"] in allowed]
        return rows

    async def scan_model_watches(self) -> int:
        """A watched phone is told once its lowest price in any store breaks the lowest it was told about."""
        if self.model_notify is None or self.quiet:
            return 0
        users = {u["chat_id"]: u for u in self.db.users()}
        lows: dict[str, object] = {}
        sent = 0
        for w in self.db.model_watches():
            u = users.get(w["chat_id"])
            if not u or u["paused"]:
                continue
            if w["model"] not in lows:
                lows[w["model"]] = self.db.model_low(w["model"])
            row = lows[w["model"]]
            gone = f"moos:{w['chat_id']}:{w['model']}"
            if row is None:                      # sold out everywhere: say so when a store has it again
                self.db.meta_set(gone, "1")
                continue
            back = self.db.meta_get(gone, "0") == "1"
            if back:
                self.db.meta_set(gone, "0")
            # a new low by at least 1% (and not a "half price" that is really another phone)
            elif not (w["best"] * 0.5 <= row["last_price"] <= w["best"] * 0.99):
                continue
            else:                                # a target asked for ("🎯 لو نزل 10%"): quiet until it is reached
                tgt = self.db.meta_get(f"mtgt:{w['chat_id']}:{w['model']}", "").partition(":")[2]
                if tgt and row["last_price"] > float(tgt):
                    continue
                if tgt:                          # reached: back to every new low
                    self.db.meta_set(f"mtgt:{w['chat_id']}:{w['model']}", f"{int(time.time())}:")
            try:
                await self.model_notify(w["chat_id"], w, row, back=back)
                sent += 1
            except Exception as e:
                log.warning("model alert to %s failed: %s", w["chat_id"], e)
            self.db.set_model_best(w["chat_id"], w["model"], row["last_price"])
        return sent

    async def scan_keywords(self, sent_to: dict | None = None) -> int:
        """Tell users when the cheapest product matching their words gets cheaper (or hits their price)."""
        if self.keyword_notify is None:
            return 0
        users = {u["chat_id"]: u for u in self.db.users()}
        sent = 0
        for k in self.db.keywords():
            u = users.get(k["chat_id"])
            if u is None:
                continue
            from .query import parse_budget, parse_monthly
            monthly, words = parse_monthly(k["keyword"])
            if monthly:
                sent += await self._scan_monthly_watch(k, monthly, words, u)
                continue
            budget = parse_budget(k["keyword"])
            if budget.any and budget.words:
                sent += await self._scan_budget_watch(k, budget, u["stores"])
                continue
            rows = self.keyword_matches(k["keyword"], u["stores"])
            if not rows:
                continue
            cheapest = rows[0]
            price = cheapest["last_price"]
            best, target = k["best"], k["target"]
            hit_target = target and price <= target and (best is None or best > target)
            dropped = best is not None and price < best * 0.97
            if best is None:
                self.db.set_keyword_best(k["id"], price)
            elif hit_target or dropped:
                if not self.quiet and self.db.should_alert(k["chat_id"], f"kw:{k['id']}:{cheapest['key']}", price):
                    try:
                        await self.keyword_notify(k["chat_id"], k, rows, best)
                        self.db.mark_alert(k["chat_id"], f"kw:{k['id']}:{cheapest['key']}", price)
                        sent += 1
                    except Exception:
                        log.exception("keyword alert failed")
                self.db.set_keyword_best(k["id"], price)
            elif price > best * 1.05:
                self.db.set_keyword_best(k["id"], price)   # it went back up: the next drop counts again
        return sent

    async def _scan_monthly_watch(self, k, monthly: float, words: str, user) -> int:
        """'موبايل قسطه 2000 في الشهر': tell when a model *comes into* the monthly payment (cheaper, or a longer
        0% plan). The models already in it are remembered the first time, quietly."""
        if self.monthly_notify is None or self.quiet:
            return 0
        bank = user["bank"] if "bank" in user.keys() else None
        _, models = self.db.monthly_search(words, monthly, bank, user["stores"].split(","))
        ids = {m["row"]["model_key"] or m["row"]["key"] for m in models}
        known_raw = self.db.meta_get(f"kwm:{k['id']}")
        known = set(json.loads(known_raw)) if known_raw else None
        self.db.meta_set(f"kwm:{k['id']}", json.dumps(sorted(ids | (known or set()))))
        if known is None:
            return 0
        for m in models[:20]:                     # dearest first: the strongest newcomer wins
            r = m["row"]
            mk = r["model_key"] or r["key"]
            if mk in known:
                continue
            try:
                await self.monthly_notify(k["chat_id"], k, monthly, r, self.db.card_months(r, bank))
                self.db.mark_alert(k["chat_id"], f"kwm:{k['id']}:{mk}", r["last_price"])
                return 1
            except Exception:
                log.exception("monthly watch alert failed")
                return 0
        return 0

    async def _scan_budget_watch(self, k, budget, stores: str) -> int:
        """'موبايل سامسونج تحت 15000': tell when a model *comes into* the budget (it cost more in the last
        3 days). Models that were in it already stay quiet, so the alert means something changed."""
        if self.budget_notify is None or self.quiet:
            return 0
        _, models = self.db.budget_search(budget.words, budget.low, budget.high, stores.split(","))
        now = int(time.time())
        for m in models[:20]:                     # dearest first: the strongest newcomer wins
            r = m["row"]
            keys = self.db.model_keys(r)
            q = ",".join("?" for _ in keys)
            before = self.db.con.execute(
                f"SELECT MAX(price) FROM prices WHERE key IN ({q}) AND ts BETWEEN ? AND ?",
                [*keys, now - 3 * 86400, now - 2 * 3600]).fetchone()[0]
            limit_ = budget.high if budget.high is not None else float("inf")
            if not before or before <= limit_ * 1.005:
                continue                          # it was already in the budget (or we never saw it)
            alert_key = f"kwb:{k['id']}:{r['model_key'] or r['key']}"
            if not self.db.should_alert(k["chat_id"], alert_key, r["last_price"]):
                continue
            try:
                await self.budget_notify(k["chat_id"], k, budget, r, before, len(m["stores"]))
                self.db.mark_alert(k["chat_id"], alert_key, r["last_price"])
                return 1
            except Exception:
                log.exception("budget watch alert failed")
                return 0
        return 0

    # ---------- coupons ----------
    def coupon_groups(self) -> dict[tuple[str, str], list[Product]]:
        """(store, coupon text) -> phones carrying it, Samsung first, then cheapest after coupon."""
        groups: dict[tuple[str, str], list[Product]] = {}
        for p in self._current_phones():
            if p.coupon:
                groups.setdefault((p.store, p.coupon), []).append(p)
        fav = self.cfg.favorite_brands
        for items in groups.values():
            items.sort(key=lambda p: ((p.brand or "") not in fav, p.best_price))
        return groups

    async def send_coupon_digests(self, send, users=None, force: bool = False) -> int:
        """send(chat_id, store, coupon, phones). New coupons go out right away; known ones once a day."""
        users = users if users is not None else self.db.users()
        sent = 0
        for (store, coupon), phones in self.coupon_groups().items():
            if not any(p.coupon_price for p in phones):
                continue   # unknown cap: don't push it as a deal (it's still in /coupons)
            key = f"coupon:{store}:{coupon}"
            for u in users:
                if store not in u["stores"].split(","):
                    continue
                if not force and self.db.sent_within(u["chat_id"], key, COUPON_DIGEST_EVERY):
                    continue
                try:
                    await send(u["chat_id"], store, coupon, phones)
                    self.db.mark_alert(u["chat_id"], key, 0)
                    sent += 1
                except Exception:
                    log.exception("coupon digest failed for %s", u["chat_id"])
        return sent
