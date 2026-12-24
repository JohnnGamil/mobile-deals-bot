"""Price history as a picture: one line per store for the same product.

Labels are in English and numbers only: matplotlib can't join Arabic letters, and the
Arabic explanation goes in the message caption instead.
"""
from __future__ import annotations

import io
import time
from datetime import datetime
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")
COLORS = ["#2563eb", "#dc2626", "#16a34a", "#d97706", "#7c3aed", "#0891b2", "#db2777", "#4b5563"]


async def draw(kind: str, data) -> bytes | None:
    """'price' or 'index' as a PNG. On a small server (CHARTS_APART=1) in a process of its own: matplotlib would keep
    100 MB in the bot for ever after one picture."""
    import asyncio
    import os
    import pickle
    import sys
    from pathlib import Path
    if os.getenv("CHARTS_APART") != "1":
        return await asyncio.to_thread(_draw, kind, data)
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pricebot.chart", kind, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        cwd=str(Path(__file__).resolve().parent.parent))
    try:
        out, _ = await asyncio.wait_for(proc.communicate(pickle.dumps(data)), 60)
        return out or None
    except asyncio.TimeoutError:
        proc.kill()
        return None


def _draw(kind: str, data) -> bytes | None:
    if kind == "price":
        return price_chart(data)
    from .market import index_chart
    return index_chart(data)


def price_chart(series: dict[str, list[tuple[int, float]]], now: int | None = None) -> bytes | None:
    """{store label: [(ts, price), ...]} -> PNG bytes, or None when there is nothing worth drawing."""
    series = {k: sorted(v) for k, v in series.items() if v}
    if not series or sum(len(v) for v in series.values()) < 2:
        return None
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
        from matplotlib.ticker import FuncFormatter
    except ImportError:
        return None
    now = now or int(time.time())
    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=130)
    try:
        lows = []
        for n, (label, points) in enumerate(sorted(series.items(), key=lambda kv: min(p for _, p in kv[1]))):
            xs = [datetime.fromtimestamp(t, CAIRO) for t, _ in points] + [datetime.fromtimestamp(now, CAIRO)]
            ys = [p for _, p in points] + [points[-1][1]]       # the last price holds until now
            color = COLORS[n % len(COLORS)]
            ax.step(xs, ys, where="post", linewidth=2.2, color=color, label=f"{label}  {ys[-1]:,.0f}")
            low_t, low_p = min(points, key=lambda tp: tp[1])
            lows.append((low_p, low_t, color))
        low_p, low_t, color = min(lows)
        ax.scatter([datetime.fromtimestamp(low_t, CAIRO)], [low_p], s=45, color=color, zorder=5)
        first = min(t for v in series.values() for t, _ in v)
        right_half = (low_t - first) > (now - first) / 2
        ax.annotate(f"lowest {low_p:,.0f}", (datetime.fromtimestamp(low_t, CAIRO), low_p),
                    textcoords="offset points", xytext=(-78 if right_half else 6, -15), fontsize=9, color=color)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
        locator = mdates.AutoDateLocator(tz=CAIRO, minticks=3, maxticks=8)
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator, tz=CAIRO))
        ax.grid(True, alpha=0.25)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.set_ylabel("EGP")
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=min(len(series), 4),
                  fontsize=9, frameon=False)   # under the chart: never on top of a line
        ymin = min(p for v in series.values() for _, p in v)
        ymax = max(p for v in series.values() for _, p in v)
        pad = max((ymax - ymin) * 0.15, ymax * 0.02)
        ax.set_ylim(ymin - pad, ymax + pad)
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        return buf.getvalue()
    finally:
        plt.close(fig)


if __name__ == "__main__":               # draw() on a small server: the numbers on stdin, the picture on stdout
    import pickle
    import sys
    sys.stdout.buffer.write(_draw(sys.argv[1], pickle.loads(sys.stdin.buffer.read())) or b"")
