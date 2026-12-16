"""Only one copy of the bot may ask Telegram for messages (getUpdates) at a time.

If the laptop and the GitHub Actions copy both poll, Telegram rejects one of them
("Conflict: terminated by other getUpdates request"). The rules:

  * The cloud copy reads the laptop's heartbeat when it starts, and never polls while
    the laptop is on (not even in a forced test run: it then only crawls).
  * The laptop asks GitHub, before it polls and then every minute, whether a cloud run
    is answering Telegram right now. If one is, the laptop waits for it to finish.
    It asks again right after any network error, because a long outage is exactly
    when the cloud copy takes over (the heartbeat stopped).
  * If GitHub can't be asked (no gh CLI, GitHub down), the laptop polls: it is the
    main copy, and the cloud copy won't start while its heartbeat is fresh.

The laptop asks with the GitHub CLI (gh), which is already logged in on this PC.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil

log = logging.getLogger("pricebot.handoff")

WORKFLOW = "bot.yml"
CHECK_STEP = "Is the laptop running the bot?"
POLL_STEP = "Run the bot once"          # the only step that asks Telegram for messages
QUIET_STEP = "Crawl only (the laptop answers Telegram)"
_WIN_GH = r"C:\Program Files\GitHub CLI\gh.exe"


def gh_path() -> str | None:
    p = os.getenv("GH_CLI") or shutil.which("gh")
    if p:
        return p
    return _WIN_GH if os.path.exists(_WIN_GH) else None


def enabled() -> bool:
    return os.getenv("RUNNER", "laptop") != "cloud" and bool(os.getenv("SYNC_REPO")) and bool(gh_path())


async def _gh(*args: str, timeout: float = 30) -> object:
    flags = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW
    proc = await asyncio.create_subprocess_exec(gh_path(), "api", *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, creationflags=flags)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise RuntimeError("gh timed out")
    if proc.returncode:
        raise RuntimeError(err.decode("utf-8", "replace").strip()[:200])
    return json.loads(out or b"null")


def run_is_answering(jobs: list[dict]) -> bool:
    """Could this (unfinished) cloud run be polling Telegram now or in a moment?"""
    if not jobs:
        return True                               # not started yet: it hasn't decided
    for job in jobs:
        if job.get("status") in ("queued", "waiting", "pending", "requested"):
            return True
        steps = {s.get("name"): s for s in job.get("steps") or []}
        check, poll = steps.get(CHECK_STEP), steps.get(POLL_STEP)
        if not check or check.get("status") != "completed":
            return True                           # still deciding whether the laptop is on
        if poll is None:
            if job.get("status") != "completed" and QUIET_STEP not in steps:
                return True                       # steps not listed yet: can't tell, so wait
            continue
        if poll.get("status") != "completed" and poll.get("conclusion") != "skipped":
            return True                           # it is (or is about to be) answering
    return False


async def cloud_is_answering() -> bool | None:
    """True / False, or None when GitHub can't be asked."""
    repo = os.getenv("SYNC_REPO", "")
    try:
        data = await _gh(f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?per_page=10")
        for run in (data or {}).get("workflow_runs", []):
            if run.get("status") == "completed":
                continue
            jobs = await _gh(f"repos/{repo}/actions/runs/{run['id']}/jobs")
            if run_is_answering((jobs or {}).get("jobs", [])):
                return True
        return False
    except Exception as e:
        log.info("handoff: can't ask GitHub about cloud runs (%s)", e)
        return None


async def heartbeat() -> None:
    """Tell the cloud copy right now that the laptop is on (the supervisor also does it every 5 min)."""
    import time
    try:
        flags = 0x08000000 if os.name == "nt" else 0
        proc = await asyncio.create_subprocess_exec(
            gh_path(), "variable", "set", "LAPTOP_SEEN", "-R", os.getenv("SYNC_REPO", ""), "-b", str(int(time.time())),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, creationflags=flags)
        await asyncio.wait_for(proc.wait(), 60)
    except Exception as e:
        log.info("handoff: heartbeat failed (%s)", e)
