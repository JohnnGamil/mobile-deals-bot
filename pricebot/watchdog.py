"""If the bot's event loop stands still (on 2026-12-17 a database copy froze it for 20 minutes and nobody
knew), write where it is stuck to the log and exit, so supervisor.pyw starts a fresh copy.

The loop calls beat() every few seconds; a separate thread checks the beats. A laptop that slept is not
a freeze: when the checking thread itself was away far longer than its pause, the clock starts over."""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
import traceback

log = logging.getLogger(__name__)


class Watchdog:
    def __init__(self, limit: float = 300, check: float = 2, on_freeze=None, slow: float = 10):
        self.limit, self.check, self.slow = limit, check, slow
        self.stalls: list[tuple[float, str]] = []      # (seconds, where): shorter stalls, worth fixing too
        self._reported = None
        self.on_freeze = on_freeze or (lambda: os._exit(3))
        self.last = time.monotonic()
        self.main = threading.main_thread().ident
        self._stop = threading.Event()
        self.fired = False

    def beat(self) -> None:
        self.last = time.monotonic()

    def stuck_at(self) -> str:
        frame = sys._current_frames().get(self.main)
        return "".join(traceback.format_stack(frame)[-12:]) if frame else "(no main thread)"

    def _watch(self) -> None:
        prev = time.monotonic()
        while not self._stop.wait(self.check):
            now = time.monotonic()
            if now - prev > max(self.check * 3, self.limit / 2):     # the whole laptop slept: not a freeze
                self.last = now
            prev = now
            if now - self.last > self.slow and self._reported != self.last:    # once per stall
                self._reported = self.last
                where = self.stuck_at()
                self.stalls.append((now - self.last, where))
                del self.stalls[:-20]
                log.warning("watchdog: the bot is held up for %.0f s (people wait for replies). At:\n%s",
                            now - self.last, where)
            if now - self.last > self.limit:
                self.fired = True
                log.error("watchdog: the bot stood still for %.0f s, restarting it. Stuck at:\n%s",
                          now - self.last, self.stuck_at())
                for h in logging.getLogger().handlers:
                    try:
                        h.flush()
                    except Exception:
                        pass
                self.on_freeze()
                return

    def start(self) -> "Watchdog":
        threading.Thread(target=self._watch, name="watchdog", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()


async def keep_beating(dog: Watchdog, every: float = 5) -> None:
    import asyncio
    while True:
        dog.beat()
        await asyncio.sleep(every)
