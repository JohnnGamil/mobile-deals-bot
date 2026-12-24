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

  * An always-on server copy (RUNNER=server, see deploy/) comes before both: it writes SERVER_SEEN every 5 minutes.
    While that is fresh it answers Telegram and sends the evening summary; the laptop goes on crawling (some stores
    only answer a home connection), alerting and syncing, and answers again when the server goes quiet.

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
STANDBY_STEP = "Stand by while the laptop runs the bot"   # saw the laptop on at its start: never polls
PAUSE_JOB = "pause"
_WIN_GH = r"C:\Program Files\GitHub CLI\gh.exe"


def gh_path() -> str | None:
    p = os.getenv("GH_CLI") or shutil.which("gh")
    if p:
        return p
    return _WIN_GH if os.path.exists(_WIN_GH) else None


def enabled() -> bool:
    return os.getenv("RUNNER", "laptop") not in ("cloud", "server") and bool(os.getenv("SYNC_REPO")) and bool(gh_path())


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


SERVER_FRESH_S = 15 * 60
SERVER_ON = False        # what the last look said: the laptop leaves the evening summary to the server


async def server_is_on() -> bool:
    """Is an always-on server copy answering Telegram? (No such copy, or GitHub can't be asked: as it was last time,
    for as long as that can be true.)"""
    global SERVER_ON, _server_seen
    import time
    try:
        data = await _gh(f"repos/{os.getenv('SYNC_REPO', '')}/actions/variables/SERVER_SEEN")
        _server_seen = float((data or {}).get("value") or 0)
    except Exception as e:
        if "404" in str(e) or "Not Found" in str(e):
            _server_seen = 0.0
        else:
            log.info("handoff: can't ask GitHub about the server (%s)", e)
    SERVER_ON = time.time() - _server_seen < SERVER_FRESH_S
    return SERVER_ON


_server_seen = 0.0
RECHECK_S = 10
BEAT_OK_AT = 0.0         # when GitHub last took the laptop's heartbeat (LAPTOP_SEEN); runs count it fresh for 20 min


def _beat_fresh() -> bool:
    import time
    return time.time() - BEAT_OK_AT < 600


def run_is_answering(jobs: list[dict]) -> bool:
    """Could this (unfinished) cloud run be polling Telegram now or in a moment?"""
    # not started yet: it decides at its start. With a fresh heartbeat it will see the laptop on and stand by,
    # so waiting for it only leaves nobody answering (02:06: a scheduled run queued behind a standing-by one)
    if not jobs:
        return not _beat_fresh()
    jobs = [j for j in jobs if j.get("name") != PAUSE_JOB]    # waiting for its half hour: it does nothing yet
    if not jobs:
        return not _beat_fresh()
    for job in jobs:
        if job.get("status") in ("queued", "waiting", "pending", "requested"):
            if _beat_fresh():
                continue
            return True
        steps = {s.get("name"): s for s in job.get("steps") or []}
        check, poll = steps.get(CHECK_STEP), steps.get(POLL_STEP)
        if not check or check.get("status") != "completed":
            return True                           # still deciding whether the laptop is on
        standby = steps.get(STANDBY_STEP)
        if standby and standby.get("conclusion") != "skipped" and standby.get("status") in ("in_progress", "completed"):
            continue                              # it saw the laptop on: it only waits, then starts the next run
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
                # a run that just started looks like this for a second or two (its laptop check done, its
                # stand-by step not started yet): ask again before handing Telegram over for nothing
                await asyncio.sleep(RECHECK_S)
                jobs = await _gh(f"repos/{repo}/actions/runs/{run['id']}/jobs")
                if run_is_answering((jobs or {}).get("jobs", [])):
                    return True
        return False
    except Exception as e:
        log.info("handoff: can't ask GitHub about cloud runs (%s)", e)
        return None


_chain_checked = [0.0]


async def keep_cloud_chain() -> None:
    """Each cloud run starts the next one (GitHub's own 15-minute schedule fired about once a day). If that chain
    broke, start it again, so a cloud copy is always there to take over when the laptop goes off.
    Checked at most every 20 minutes."""
    import time
    if not enabled() or time.time() - _chain_checked[0] < 20 * 60:
        return
    _chain_checked[0] = time.time()
    repo = os.getenv("SYNC_REPO", "")
    try:
        active = 0
        for status in ("queued", "in_progress", "waiting"):
            data = await _gh(f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?status={status}&per_page=5")
            active += (data or {}).get("total_count", 0)
        if active:
            return
        flags = 0x08000000 if os.name == "nt" else 0
        proc = await asyncio.create_subprocess_exec(
            gh_path(), "workflow", "run", WORKFLOW, "-R", repo, "--ref", "main",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, creationflags=flags)
        _, err = await asyncio.wait_for(proc.communicate(), 60)
        log.info("handoff: no cloud run waiting, started one (%s)", "ok" if proc.returncode == 0
                 else err.decode("utf-8", "replace").strip()[:120])
    except Exception as e:
        log.info("handoff: can't check the cloud runs (%s)", e)


async def heartbeat() -> None:
    """Tell the cloud copy right now that the laptop is on (the supervisor also does it every 5 min)."""
    import time
    try:
        flags = 0x08000000 if os.name == "nt" else 0
        proc = await asyncio.create_subprocess_exec(
            gh_path(), "variable", "set", "LAPTOP_SEEN", "-R", os.getenv("SYNC_REPO", ""), "-b", str(int(time.time())),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, creationflags=flags)
        if await asyncio.wait_for(proc.wait(), 60) == 0:
            global BEAT_OK_AT
            BEAT_OK_AT = time.time()
    except Exception as e:
        log.info("handoff: heartbeat failed (%s)", e)
