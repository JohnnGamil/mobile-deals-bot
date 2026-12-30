"""Reads a store's ordinary product page the way a visitor sees it, for plans that are drawn in the browser only
(Vodafone's and Raya's tables). It opens the page in the computer's own Edge or Chrome, in the background, under the
bot's own name (never a visitor's), presses what the page offers to show the plans, and returns the text on it.
Where there is no such browser (the server, GitHub) it returns None and the laptop's reading, which every copy gets, counts.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)
_PLACES = [r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe", r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
           r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"]

# the stores' visitor counters: a bot isn't a visitor
_NOT_VISITORS = ["*.google-analytics.com", "*.analytics.google.com", "analytics.google.com", "*.googletagmanager.com",
                 "*.doubleclick.net", "*.facebook.net", "*.facebook.com", "*.tiktok.com", "*.hotjar.com", "*.clarity.ms"]


def browser_path() -> str | None:
    if os.name != "nt":
        return None
    return next((p for p in map(os.path.expandvars, _PLACES) if os.path.exists(p)), None)


async def read_page(url: str, user_agent: str, steps: list[str], timeout: float = 75) -> list | None:
    """Opens the page and runs each step (JavaScript that may wait) in it, one after the other: their answers."""
    exe = browser_path()
    if not exe:
        return None
    try:
        import websockets
    except ImportError:
        return None
    home = tempfile.mkdtemp(prefix="pricebot-page-")
    proc = await asyncio.create_subprocess_exec(
        exe, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", "--mute-audio",
        "--blink-settings=imagesEnabled=false", "--window-size=1200,1600", f"--user-data-dir={home}",
        f"--user-agent={user_agent}", "--host-resolver-rules=" + ",".join(f"MAP {h} 0.0.0.0" for h in _NOT_VISITORS), "--remote-debugging-port=0", "about:blank",
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    ws = None

    async def work():
        nonlocal ws
        port_file = Path(home) / "DevToolsActivePort"
        while not (port_file.exists() and len(port_file.read_text().split()) >= 2):
            await asyncio.sleep(0.3)
        port, path = port_file.read_text().split()[:2]
        ws = await websockets.connect(f"ws://127.0.0.1:{port}{path}", max_size=None, proxy=None)
        count = 0

        async def call(method, session=None, **params):
            nonlocal count
            count += 1
            await ws.send(json.dumps({"id": count, "method": method, "params": params,
                                      **({"sessionId": session} if session else {})}))
            while True:
                got = json.loads(await ws.recv())
                if got.get("id") == count:
                    if "error" in got:
                        raise RuntimeError(got["error"].get("message"))
                    return got["result"]
        target = (await call("Target.createTarget", url="about:blank"))["targetId"]
        page = (await call("Target.attachToTarget", targetId=target, flatten=True))["sessionId"]
        await call("Page.navigate", page, url=url)
        out = []
        for step in steps:
            r = await call("Runtime.evaluate", page, expression=step, awaitPromise=True, returnByValue=True)
            out.append(r.get("result", {}).get("value"))
        return out
    try:
        return await asyncio.wait_for(work(), timeout)
    finally:
        try:
            if ws is not None:
                await asyncio.wait_for(ws.send(json.dumps({"id": 0, "method": "Browser.close"})), 5)
                await asyncio.wait_for(proc.wait(), 10)
        except Exception:
            pass
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        await asyncio.sleep(0.5)
        shutil.rmtree(home, ignore_errors=True)
