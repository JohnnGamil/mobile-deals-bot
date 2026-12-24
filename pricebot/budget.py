"""Staying inside a host's free allowance.

Railway's Free plan gives $5 of usage a month and stops the service when it is used up. It charges by the minute for the
memory the container holds ($10 per GB a month) and the processor it uses ($20 per core a month), so the bot can work out
its own bill from the container's counters. Ahead of the month's pace it crawls less often; with only small change left
it hands Telegram over to the next server and rests until the month turns.

BUDGET_USD (0 or unset: no limit, nothing is measured) and BUDGET_START, the day the plan began (2026-12-24): the
allowance renews on that day of every month.
"""
from __future__ import annotations

import calendar
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("pricebot.budget")

GB_MINUTE = 0.000231          # memory, $ per GB per minute
CPU_MINUTE = 0.000463         # processor, $ per core per minute
DISK_MINUTE = 0.00000347      # volume, $ per GB per minute
HEAD_START = 0.40             # the first days may run ahead of the even pace by this much
RESERVE = 0.20                # what is left for resting: the empty container still costs a little
CGROUP = Path("/sys/fs/cgroup")


def memory_now(root: Path = CGROUP) -> int:
    """Bytes the container holds (what the bill counts), or this process's own when the counters aren't there."""
    try:
        return int((root / "memory.current").read_text())
    except (OSError, ValueError):
        pass
    try:                                                          # cgroup v1
        return int((root / "memory/memory.usage_in_bytes").read_text())
    except (OSError, ValueError):
        pass
    try:
        return int(Path("/proc/self/statm").read_text().split()[1]) * 4096
    except (OSError, ValueError, IndexError):
        return 0


def cpu_seconds(root: Path = CGROUP) -> float:
    try:
        for line in (root / "cpu.stat").read_text().splitlines():
            if line.startswith("usage_usec"):
                return int(line.split()[1]) / 1e6
    except (OSError, ValueError, IndexError):
        pass
    t = os.times()
    return t.user + t.system + t.children_user + t.children_system


def month_of(start: str, now: float) -> tuple[float, float]:
    """The month that began on the same day as the plan: (its first second, its last)."""
    try:
        day = datetime.strptime(start, "%Y-%m-%d").day
    except ValueError:
        day = 1
    t = datetime.fromtimestamp(now, timezone.utc)

    def at(y: int, m: int) -> datetime:
        y, m = (y - 1, 12) if m == 0 else (y + 1, 1) if m == 13 else (y, m)
        return datetime(y, m, min(day, calendar.monthrange(y, m)[1]), tzinfo=timezone.utc)
    first = at(t.year, t.month)
    if first > t:
        return at(t.year, t.month - 1).timestamp(), first.timestamp()
    return first.timestamp(), at(t.year, t.month + 1).timestamp()


class Meter:
    def __init__(self, db, limit: float | None = None, start: str | None = None, disk_gb: float = 0.5,
                 root: Path = CGROUP):
        self.db, self.root, self.disk_gb = db, root, disk_gb
        self.limit = float(os.getenv("BUDGET_USD", "0") or 0) if limit is None else limit
        self.start = os.getenv("BUDGET_START", "") if start is None else start
        self.last: tuple[float, float] | None = None              # (time, processor seconds)

    @property
    def on(self) -> bool:
        return self.limit > 0

    def _key(self, now: float) -> str:
        return "spent:" + time.strftime("%Y-%m-%d", time.gmtime(month_of(self.start, now)[0]))

    def spent(self, now: float | None = None) -> float:
        return float(self.db.meta_get(self._key(now or time.time()), "0") or 0)

    def tick(self, now: float | None = None) -> float:
        """Add what the time since the last tick cost. Returns the month's total so far."""
        now = now or time.time()
        cpu = cpu_seconds(self.root)
        if not self.on:
            return 0.0
        total = self.spent(now)
        if self.last:
            minutes = max(0.0, now - self.last[0]) / 60
            total += (minutes * (memory_now(self.root) / 1e9 * GB_MINUTE + self.disk_gb * DISK_MINUTE)
                      + max(0.0, cpu - self.last[1]) / 60 * CPU_MINUTE)
            self.db.meta_set(self._key(now), round(total, 5))
        self.last = (now, cpu)
        return total

    def allowed(self, now: float | None = None) -> float:
        """How much may be gone by now for the money to last the month."""
        now = now or time.time()
        first, last = month_of(self.start, now)
        return HEAD_START + (self.limit - RESERVE - HEAD_START) * (now - first) / (last - first)

    def state(self, now: float | None = None) -> str:
        """'ok', 'save' (ahead of the pace: crawl less) or 'rest' (nearly used up)."""
        if not self.on:
            return "ok"
        spent = self.spent(now)
        if spent >= self.limit - RESERVE:
            return "rest"
        return "save" if spent > self.allowed(now) else "ok"

    def until(self, now: float | None = None) -> str:
        """The day the allowance renews, for people: 24/1."""
        t = time.gmtime(month_of(self.start, now or time.time())[1])
        return f"{t.tm_mday}/{t.tm_mon}"


def cached_now(root: Path = CGROUP) -> int:
    """Bytes of files the system keeps in memory for this container."""
    try:
        for line in (root / "memory.stat").read_text().splitlines():
            if line.startswith("file "):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def drop_cache(paths: list[str]) -> None:
    """Let go of the disk cache of the database's files, from a process of its own. Never open them here by hand:
    POSIX gives up all of a process's locks on a file with the first close, SQLite's too, and the crawl process then
    takes itself for the last one out and clears the log away under our feet (seen in the trial of 24 December:
    "database disk image is malformed")."""
    if os.name == "nt":
        return
    import subprocess
    for p in paths:
        try:
            subprocess.run(["dd", f"if={p}", "iflag=nocache", "count=0", "status=none"], timeout=20, check=False,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return


def give_back(paths: list[str] = ()) -> None:
    """Return memory we don't need: freed heap, and the disk cache of code files read whole (the container is charged
    for both). Linux only; elsewhere it does nothing. For the database's files: drop_cache()."""
    if not hasattr(os, "posix_fadvise"):
        return
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass
    for p in paths:
        try:
            fd = os.open(p, os.O_RDONLY)
        except OSError:
            continue
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        except OSError:
            pass
        finally:
            os.close(fd)


def code_files() -> list[str]:
    """Every library file read at the start: needed once, cached (and charged) for ever after."""
    import sys
    out = []
    for m in list(sys.modules.values()):
        for f in (getattr(m, "__cached__", None), getattr(m, "__file__", None)):
            if f:
                out.append(f)
    return out
