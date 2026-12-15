"""Automatic crawling and alerting. Telegram-agnostic.

Every CRAWL_MINUTES the scanner walks the configured listings (all phones on
Jumia, Samsung phones, flash sales, phone searches on Amazon), records every
price, and alerts users about phones whose price dropped well below what we
have been seeing.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Awaitable, Callable

from .config import Config
from .db import DB
from .deals import DealInfo, analyze
from .stores import Product, Store, StoreBlocked, StoreUnavailable
from .verify import model_key

log = logging.getLogger(__name__)

# notify(chat_id, product, deal_info, reason)
Notify = Callable[[int | str, Product, DealInfo, str], Awaitable[None]]

COUPON_DIGEST_EVERY = 24 * 3600   # resend the same coupon list at most once a day
MAX_ALERTS_PER_RUN = 8   # per user, strongest first: a big sale day must not flood the chat


class Scanner:
    def __init__(self, cfg: Config, db: DB, stores: dict[str, Store], notify: Notify):
        self.cfg, self.db, self.stores, self.notify = cfg, db, stores, notify
        self.last_run: dict = {}
        self.new_codes: list[dict] = []

    def store_for_url(self, url: str) -> Store | None:
        return next((s for s in self.stores.values() if s.owns(url)), None)

    async def _alert(self, chat_id, p: Product, d: DealInfo, reason: str = "") -> bool:
        if not self.db.should_alert(chat_id, p.key, p.best_price):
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
        """Why this phone deserves an alert at this user's level, or None."""
        thr = self.threshold(min_drop, p)
        star = "⭐ " if (p.brand or "").lower() in self.cfg.favorite_brands else ""
        if d.is_deal(thr):
            if d.drop_with_coupon >= thr and d.drop_with_coupon > max(d.drop_vs_avg, d.drop_vs_prev):
                return f"{star}🎟️ عرض بالكوبون"
            return f"{star}📱 نزول حقيقي في السعر"
        if allow_new and d.vs_others is not None and d.vs_others >= thr + 5:
            return f"{star}🏷️ أرخص من باقي المتاجر بـ {d.vs_others:.0f}%"
        if not d.has_history and allow_new:
            if d.claimed_discount >= max(self.cfg.new_item_min_claimed, thr) and d.claim_verified:
                return f"{star}🆕 خصم كبير واتأكدنا منه من باقي المتاجر"
            if p.coupon_price and (p.price - p.coupon_price) / p.price * 100 >= thr:
                return f"{star}🎟️ كوبون خصم"
        return None

    async def handle(self, p: Product, d: DealInfo, users, sent_to: dict, allow_new: bool) -> int:
        sent = 0
        for u in users:
            chat = u["chat_id"]
            if p.store not in u["stores"].split(",") or sent_to.get(chat, 0) >= MAX_ALERTS_PER_RUN:
                continue
            reason = self.reason_for(p, d, u["min_drop"], allow_new)
            if reason and await self._alert(chat, p, d, reason):
                sent_to[chat] = sent_to.get(chat, 0) + 1
                sent += 1
        if self.cfg.channel_id and not d.fake_discount and d.is_deal(self.threshold(self.cfg.channel_min_drop, p)):
            await self._alert(self.cfg.channel_id, p, d)
        return sent

    # ---------- crawling ----------
    async def _crawl_store(self, store: Store, targets: list[tuple[str, int]]) -> list[Product]:
        found: list[Product] = []
        for target, pages in targets:
            if store.blocked:
                log.info("%s paused (blocked), skipping the rest of its targets", store.label)
                break
            try:
                found += await store.crawl(target, pages)
            except (StoreBlocked, StoreUnavailable):
                break
            except Exception as e:
                log.warning("crawl %s %s failed: %s", store.name, target, e)
        return found

    async def refresh_codes(self) -> list[dict]:
        """Read the discount codes page once per crawl; returns codes seen for the first time."""
        from .stores.feeds import fetch_codes
        found: list[dict] = []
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
        if not found:
            return []
        had_codes = bool(self.db.codes(max_age=10**9))
        new = self.db.save_codes(found)
        return new if had_codes else []   # first run: just remember them, no flood

    def code_info(self, store: str, coupon_text: str):
        """-> (code, max discount in EGP or None) for the current code matching this coupon."""
        import re
        m = re.search(r"(\d+)\s*%", coupon_text or "")
        for c in self.db.codes():
            if c["store"] == store and (m is None or re.search(rf"\b{m.group(1)}\s*%", c["details"])):
                from .messages import code_cap
                return c["code"], code_cap(c["details"])
        return None, None

    def code_for(self, store: str, coupon_text: str) -> str | None:
        """'كوبون من نون: خصم 10%' -> 'OM30' when a current code of that store gives that percent."""
        import re
        m = re.search(r"(\d+)\s*%", coupon_text or "")
        for c in self.db.codes():
            if c["store"] == store and (m is None or re.search(rf"\b{m.group(1)}\s*%", c["details"])):
                return c["code"]
        return None

    async def crawl_all(self) -> dict:
        started = time.time()
        self.new_codes = await self.refresh_codes()
        per_store: dict[str, list[tuple[str, int]]] = {}
        for store_name, target, pages in self.cfg.crawl:
            store = self.stores.get(store_name)
            if store is None:
                continue
            gap = getattr(store, "min_interval", 0)
            if gap and started - float(self.db.meta_get(f"crawled:{store_name}", "0") or 0) < gap:
                continue   # crawled recently enough
            per_store.setdefault(store_name, []).append((target, pages))
        for s in per_store:
            if getattr(self.stores[s], "min_interval", 0):
                self.db.meta_set(f"crawled:{s}", started)
        results = await asyncio.gather(*(self._crawl_store(self.stores[s], t) for s, t in per_store.items()))
        users = self.db.users()
        # the very first crawl only builds history: no "new item" alerts from an empty database
        warm = self.db.stats()["points"] > 0
        seen: set[str] = set()
        phones: list[tuple[Product, DealInfo]] = []
        counts = {"products": 0, "mobiles": 0, "alerts": 0}
        for products in results:
            for p in products:
                if p.key in seen:
                    continue
                seen.add(p.key)
                counts["products"] += 1
                if p.coupon and "الكود" not in p.coupon:
                    code, cap = self.code_info(p.store, p.coupon)
                    if code:
                        p.coupon = f"{p.coupon} — الكود: {code}"
                        pct = re.search(r"(\d+)\s*%", p.coupon)
                        if cap and pct:   # real saving = percent of price, but never above the cap
                            p.coupon_price = round(p.price - min(p.price * int(pct.group(1)) / 100, cap), 2)
                self.db.record(p)
                if p.category == "mobiles":
                    phones.append((p, analyze(self.db, p)))
        counts["mobiles"] = len(phones)
        phones.sort(key=lambda x: -(x[1].best_drop if x[1].has_history else x[1].claimed_discount))
        sent_to: dict = {}
        for p, d in phones:
            counts["alerts"] += await self.handle(p, d, users, sent_to, warm)
        counts["seconds"] = round(time.time() - started)
        counts["blocked"] = [s.label for s in self.stores.values() if s.blocked]
        self.last_run = {**counts, "at": int(time.time())}
        log.info("crawl done: %s", self.last_run)
        return self.last_run

    # ---------- products a user tracks by link (optional) ----------
    async def check_product(self, url: str) -> tuple[Product | None, DealInfo | None]:
        store = self.store_for_url(url)
        if store is None:
            return None, None
        p = await store.fetch(url)
        if p is None:
            return None, None
        self.db.record(p)
        return p, analyze(self.db, p)

    async def scan_watches(self) -> None:
        by_key: dict[str, list] = {}
        for w in self.db.watches():
            by_key.setdefault(w["key"], []).append(w)
        users = {u["chat_id"]: u for u in self.db.users()}
        for key, ws in by_key.items():
            try:
                p, d = await self.check_product(ws[0]["url"])
            except (StoreBlocked, StoreUnavailable):
                continue
            except Exception as e:
                log.warning("watch %s failed: %s", key, e)
                continue
            if p is None or d is None:
                continue
            for w in ws:
                u = users.get(w["chat_id"])
                if not u:
                    continue
                if w["target"] and p.best_price <= w["target"]:
                    await self._alert(w["chat_id"], p, d, f"🎯 وصل للسعر اللي طلبته ({w['target']:,.0f} ج.م)")
                elif d.drop_vs_prev >= 3 or d.is_deal(u["min_drop"]):
                    await self._alert(w["chat_id"], p, d, "👀 منتج بتتابعه سعره نزل")

    # ---------- best current phone deals, for /top and digests ----------
    def _current_phones(self, brand: str | None = None) -> list[Product]:
        out = []
        for r in self.db.recent(int(time.time()) - 6 * 3600, "mobiles"):
            if brand and (r["brand"] or "") != brand:
                continue
            out.append(Product(store=r["store"], sku=r["sku"], title=r["title"], price=r["last_price"],
                               url=r["url"], list_price=r["last_list_price"], image=r["image"],
                               brand=r["brand"], category=r["category"], coupon=r["coupon"],
                               coupon_price=r["coupon_price"]))
        return out

    @staticmethod
    def saving_pct(p: Product, d: DealInfo) -> float:
        """How good the deal looks right now: real drop, store discount or coupon, whichever is biggest."""
        coupon = (p.price - p.coupon_price) / p.price * 100 if p.coupon_price and p.coupon_price < p.price else 0
        if d.fake_discount or d.claim_verified is False:
            claimed = 0                          # other stores sell it for the same or less
        elif d.claim_verified is None:
            claimed = d.claimed_discount * 0.4   # nothing to compare with: weak signal
        else:
            claimed = min(d.claimed_discount, d.vs_others * 2)
        cross = max(0.0, d.vs_others or 0.0)
        return round(max(d.best_drop if d.has_history else 0, claimed, coupon, cross), 1)

    def top_deals(self, brand: str | None = None, limit: int = 10) -> list[tuple[Product, DealInfo]]:
        out = []
        for p in self._current_phones(brand):
            d = analyze(self.db, p)
            score = self.saving_pct(p, d)
            if score > 0:
                out.append((score, p, d))
        out.sort(key=lambda x: -x[0])
        result, titles = [], set()
        for _, p, d in out:   # the same phone in several colours shows up once
            t = (p.store, model_key(p.brand, p.title) or p.title.rsplit("-", 1)[0].strip())
            if t not in titles:
                titles.add(t)
                result.append((p, d))
            if len(result) >= limit:
                break
        return result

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
