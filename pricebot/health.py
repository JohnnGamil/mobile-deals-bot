"""Is every store still working? Tells the owner when one breaks, and when it comes back.

After each crawl, every store that ran gets a verdict:
  ok      products came back
  bad     it was asked for pages but brought nothing, or most pages failed
          (usually the site changed its design, or blocks the bot in a new way)
  blocked it refused us and is paused (expected for Amazon/Noon from GitHub's servers)

Three bad runs in a row = one message to the owner, with the last error. A store that has refused
the laptop's home connection for half a day counts too, since that is not expected there (a pause of
three hours passes by itself, and nobody needs to hear about it). Back to ok = a "recovered" message.
State is kept in meta ("health:<store>"), separately in every copy of the bot.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

BAD_RUNS = 3
BLOCKED_RUNS_HOME, BLOCKED_HOURS_HOME = 6, 12


@dataclass
class StoreRun:
    tried: int = 0          # targets asked for
    failed: int = 0         # targets that raised an error
    empty: int = 0          # targets that came back with no products
    products: int = 0
    blocked: bool = False
    last_error: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def verdict(self) -> str:
        if self.blocked and self.products == 0:
            return "blocked"
        if self.tried == 0:
            return "idle"
        if self.products == 0 or (self.tried >= 3 and self.failed / self.tried >= 0.6):
            return "bad"
        return "ok"


def owner_chat() -> int | None:
    v = os.getenv("OWNER_CHAT_ID", "").strip()
    return int(v) if v.lstrip("-").isdigit() else None


def update(db, runs: dict[str, StoreRun], labels: dict[str, str], runner: str) -> list[str]:
    """Record this crawl's verdicts; return the messages to send to the owner (usually none)."""
    out = []
    now = int(time.time())
    for name, run in runs.items():
        key = f"health:{name}"
        try:
            st = json.loads(db.meta_get(key, "") or "{}")
        except ValueError:
            st = {}
        v = run.verdict
        if v == "idle":
            continue
        label = labels.get(name, name)
        st.setdefault("bad", 0)
        st.setdefault("blocked", 0)
        st["last"] = {"at": now, "verdict": v, "tried": run.tried, "failed": run.failed,
                      "products": run.products, "error": run.last_error[:200]}
        if v == "ok":
            st["ok_at"] = now
            st["avg"] = round(0.8 * st.get("avg", run.products) + 0.2 * run.products, 1)
            if st.get("alerted"):
                out.append(f"✅ <b>{label}</b> رجع يشتغل تمام ({run.products:,} منتج في آخر لفة).")
            st["bad"] = st["blocked"] = 0
            st["alerted"] = 0
        elif v == "bad":
            st["bad"] += 1
            st["blocked"] = 0
            if st["bad"] >= BAD_RUNS and not st.get("alerted"):
                since = _ago(now - st["ok_at"]) if st.get("ok_at") else "من زمان"
                why = f"\nآخر خطأ: <code>{_esc(run.last_error[:150])}</code>" if run.last_error else ""
                out.append(f"⚠️ <b>{label}</b> مش بيجيب منتجات: آخر {st['bad']} لفات فشلت "
                           f"({run.failed} من {run.tried} صفحة فيها خطأ، {run.products} منتج). "
                           f"آخر مرة اشتغل {since}.{why}\n"
                           "غالباً الموقع غيّر شكله. البوت هيفضل يحاول، وهقولك أول ما يرجع.")
                st["alerted"] = now
        elif v == "blocked":
            if not st["blocked"]:
                st["blocked_since"] = now
            st["blocked"] += 1
            if runner == "laptop" and st["blocked"] >= BLOCKED_RUNS_HOME and not st.get("alerted") \
                    and now - st.get("blocked_since", now) >= BLOCKED_HOURS_HOME * 3600:
                out.append(f"⛔ <b>{label}</b> رافض البوت من النت بتاع البيت بقاله حوالي "
                           f"{_ago(now - st.get('blocked_since', now - st['blocked'] * 30 * 60))}. البوت بيستنى ويرجع يحاول لوحده، "
                           "ومش هيحاول يتحايل على الحماية.")
                st["alerted"] = now
        db.meta_set(key, json.dumps(st, ensure_ascii=False))
    return out


def report(db, labels: dict[str, str]) -> str:
    """/health: one line per store."""
    now = int(time.time())
    icons = {"ok": "✅", "bad": "⚠️", "blocked": "⛔"}
    lines = ["🩺 <b>حالة المتاجر</b>", ""]
    for name, label in labels.items():
        try:
            st = json.loads(db.meta_get(f"health:{name}", "") or "{}")
        except ValueError:
            st = {}
        last = st.get("last")
        if not last:
            lines.append(f"▫️ <b>{label}</b>: لسه ما اتلفش عليه")
            continue
        icon = icons.get(last["verdict"], "▫️")
        what = {"ok": f"{last['products']:,} منتج", "bad": f"فشل ({last['failed']}/{last['tried']} صفحة)",
                "blocked": "رافض البوت دلوقتي (موقف مؤقتاً)"}.get(last["verdict"], last["verdict"])
        lines.append(f"{icon} <b>{label}</b>: {what} · من {_ago(now - last['at'])}")
    return "\n".join(lines)


def _ago(seconds: float) -> str:
    from .words import ago
    return ago(seconds)


def _esc(t: str) -> str:
    import html
    return html.escape(t)
