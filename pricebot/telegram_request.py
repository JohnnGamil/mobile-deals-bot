"""Sending to Telegram, again when the line drops. The library tries once: five bad seconds on a home connection and an
answer that was ready is lost, with nothing on the person's screen."""
import asyncio
import logging
import time

import httpx
from telegram.error import NetworkError, TimedOut
from telegram.request import HTTPXRequest

log = logging.getLogger("pricebot.telegram")

PAUSES = (0.5, 2.0)            # seconds before the second and the third try
SLOW = 4.0                     # an answer that took longer than this to go out is written in the log


class SteadyRequest(HTTPXRequest):
    """Three tries. A request that never left is simply sent again. One that left but got no reply may have arrived:
    it is sent again too (twice is better than never), except a photo, which Telegram may still be fetching."""

    def __init__(self, **kw):
        super().__init__(**{"connection_pool_size": 256, "connect_timeout": 4, "read_timeout": 8, "write_timeout": 8,
                            "pool_timeout": 5, **kw})

    async def do_request(self, url, method, *args, **kw):
        what, start = url.rsplit("/", 1)[-1], time.monotonic()      # "sendMessage": the rest of the address is secret
        for n in range(len(PAUSES) + 1):
            try:
                got = await super().do_request(url, method, *args, **kw)
            except NetworkError as e:                               # TimedOut is one of these
                left = not isinstance(e.__cause__, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
                if n == len(PAUSES) or not isinstance(e, TimedOut) and not isinstance(e.__cause__, httpx.TransportError) \
                        or left and what in ("sendPhoto", "sendDocument", "sendMediaGroup"):
                    log.warning("telegram: %s failed after %.0f s and %d tries (%s)", what, time.monotonic() - start,
                                n + 1, type(e.__cause__ or e).__name__)
                    raise
                await asyncio.sleep(PAUSES[n])
                continue
            took = time.monotonic() - start
            if n or took > SLOW:
                log.info("telegram: %s took %.1f s and %d tries", what, took, n + 1)
            return got
