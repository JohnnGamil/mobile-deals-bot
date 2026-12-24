"""What the two set-up scripts have in common: .env, the source to send, and telling the laptop and GitHub about a server."""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"
sys.path.insert(0, str(ROOT))
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")


def say(text: str) -> None:
    print(text, flush=True)


def stop(text: str) -> None:
    say("\n❌ " + text)
    sys.exit(1)


def settings() -> dict[str, str]:
    """The lines of .env (the bot's own secrets stay in this file: nothing here is ever printed)."""
    if not ENV.exists():
        stop(f"مش لاقي ملف .env جنب البوت: {ENV}")
    out = {}
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    if not out.get("BOT_TOKEN"):
        stop("ملف .env مفيهوش BOT_TOKEN")
    return out


def keep(name: str, value: str) -> None:
    """Write one setting into .env, the other lines as they are."""
    lines = ENV.read_text(encoding="utf-8").splitlines()
    at = next((i for i, x in enumerate(lines) if x.split("=", 1)[0].strip() == name), None)
    if at is None:
        lines.append(f"{name}={value}")
    else:
        lines[at] = f"{name}={value}"
    part = ENV.with_name(".env.part")
    part.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(part, ENV)


def git(*args: str, raw: bool = False):
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True)
    return r.stdout if raw else r.stdout.decode().strip()


def source(folder: Path) -> str:
    """The committed source, clean, into `folder`. Returns its version."""
    with tarfile.open(fileobj=io.BytesIO(git("archive", "--format=tar", "HEAD", raw=True))) as t:
        t.extractall(folder, filter="data")
    version = git("rev-parse", "HEAD")[:7]
    (folder / "VERSION").write_text(version, encoding="utf-8")
    (folder / ".gitignore").unlink(missing_ok=True)      # it lists VERSION, and Railway leaves out what it lists
    return version


def gh(*args: str, given: str | None = None) -> bool:
    exe = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    try:
        r = subprocess.run([exe, *args], input=given, capture_output=True, text=True, encoding="utf-8", timeout=60)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def add_server(url: str, main: bool) -> list[str]:
    """Put this server in the list everybody reads: the laptop's .env, and GitHub's secrets for the cloud runs (its
    logs are public, so the address is a secret there)."""
    kind = lambda u: ".".join(u.split("//")[-1].split("/")[0].split(".")[-2:])       # railway.app, pythonanywhere.com
    have = [u.strip().rstrip("/") for u in settings().get("SERVERS", "").split(",") if u.strip()]
    rest = [u for u in have if kind(u) != kind(url)]
    servers = [url, *rest] if main else [*rest, url]
    keep("SERVERS", ",".join(servers))
    repo = settings().get("SYNC_REPO", "")
    if repo:
        ok = gh("secret", "set", "SERVERS", "-R", repo, given=",".join(servers))
        # the cloud copy looks every half hour whether it is needed: the wait is GitHub's, with no machine running
        ok = ok and gh("api", "-X", "PUT", f"repos/{repo}/environments/pause", "-F", "wait_timer=30")
        ok = ok and gh("variable", "set", "PAUSE_READY", "-R", repo, "-b", "1")
        say("✔ عرّفت النسخة الاحتياطية اللي على GitHub بالسيرفر" if ok else
            "⚠️ معرفتش أكلم GitHub دلوقتي. اللابتوب عارف السيرفر، وشغّل الأمر ده تاني بعدين عشان GitHub يعرفه.")
    return servers


def wait_ready(url: str, minutes: float, hint: str, version: str = "") -> dict:
    """Until the bot on this server says it is ready (this version of it: the old one answers while the new one starts)."""
    import httpx
    from pricebot import servers
    os.environ.setdefault("BOT_TOKEN", settings()["BOT_TOKEN"])
    end, last = time.time() + minutes * 60, None
    while time.time() < end:
        try:
            last = httpx.get(url + "/health", timeout=60).json()
            if last.get("bot") != servers.secret("who")[:12] or (version and last.get("v") != version):
                last = None
            elif last.get("ready"):
                return last
        except (httpx.HTTPError, ValueError, AttributeError):
            pass
        time.sleep(4)
    stop(f"السيرفر مردّش بعد {minutes:.0f} دقيقة"
         + (f" (واقف عند: {last.get('stage')})" if last and last.get("stage") else "") + f". {hint}")
