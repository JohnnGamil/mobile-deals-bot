"""Puts the backup copy on PythonAnywhere's free plan (no card), or updates it there.

    venv\\Scripts\\python deploy\\pythonanywhere.py

It asks once for the account's name and its API token (Account -> API token), and keeps both in .env. The backup only
answers people when nothing better is awake: it can't open the stores from there.
"""
from __future__ import annotations

import getpass
import io
import json
import tempfile
import zipfile
from pathlib import Path

from shared import ROOT, add_server, keep, say, settings, source, stop, wait_ready

FROM_ENV = ("BOT_TOKEN", "BOT_CONTACT", "OWNER_CHAT_ID", "WEBAPP_URL", "AMAZON_TAG", "FAVORITE_BRANDS", "BOT_USERNAME")
# everything else is already on their Python 3.13: package -> the name it was installed under
LIBRARIES = {"telegram": "python-telegram-bot", "apscheduler": "APScheduler", "tzlocal": "tzlocal"}
WSGI = '''"""Written by deploy/pythonanywhere.py: unpacks the version it brought, then hands over to pricebot/wsgi.py."""
import json, os, shutil, sys, zipfile
ROOT, VERSION = {root!r}, {version!r}
app = f"{{ROOT}}/app-{{VERSION}}"
if not os.path.isdir(app):
    shutil.rmtree(app + ".part", ignore_errors=True)
    zipfile.ZipFile(f"{{ROOT}}/bundle-{{VERSION}}.zip").extractall(app + ".part")
    os.rename(app + ".part", app)
for old in os.listdir(ROOT):                       # the free disk is 512 MB: older versions go
    if old.startswith(("app-", "bundle-")) and VERSION not in old:
        path = f"{{ROOT}}/{{old}}"
        shutil.rmtree(path, ignore_errors=True) if os.path.isdir(path) else os.remove(path)
os.environ.update(json.load(open(f"{{ROOT}}/settings.json")))
sys.path.insert(0, app)
from pricebot.wsgi import application
'''


def bundle(version_folder: Path) -> bytes:
    """The bot and the libraries PythonAnywhere doesn't have, as one zip."""
    import importlib.metadata
    import importlib.util
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in ("pricebot", "webapp", "VERSION"):
            top = version_folder / name
            for f in [top] if top.is_file() else sorted(top.rglob("*")):
                if f.is_file() and "__pycache__" not in f.parts:
                    z.write(f, f.relative_to(version_folder).as_posix())
        for lib, installed_as in LIBRARIES.items():
            home = Path(importlib.util.find_spec(lib).origin).parent
            about = Path(str(importlib.metadata.distribution(installed_as)._path))   # apscheduler finds its parts there
            for f in [*sorted(home.rglob("*")), *sorted(about.rglob("*"))]:
                if f.is_file() and "__pycache__" not in f.parts and f.suffix not in (".pyd", ".dll"):
                    z.write(f, f.relative_to(home.parent if home in f.parents else about.parent).as_posix())
    return out.getvalue()


def main() -> None:
    import httpx
    env = settings()
    user, token = env.get("PA_USER", ""), env.get("PA_TOKEN", "")
    if not (user and token):
        say("افتح pythonanywhere.com ← Account ← API token واعمل توكن، وبعدين:")
        user = input("اسم المستخدم هناك: ").strip()
        token = getpass.getpass("التوكن (مش هيظهر وإنت بتلزقه): ").strip()
    http = httpx.Client(headers={"Authorization": f"Token {token}"}, timeout=120)
    for site in ("www.pythonanywhere.com", "eu.pythonanywhere.com"):
        api = f"https://{site}/api/v0/user/{user}"
        r = http.get(f"{api}/webapps/")
        if r.status_code == 200:
            break
    else:
        stop(f"PythonAnywhere رفض الاسم أو التوكن ({r.status_code}). راجعهم وشغّل الأمر تاني.")
    keep("PA_USER", user)
    keep("PA_TOKEN", token)
    domain = f"{user.lower()}.{'' if site.startswith('www') else 'eu.'}pythonanywhere.com"
    say("✔ دخلت على PythonAnywhere")

    def put(path: str, data: bytes) -> None:
        r = http.post(f"{api}/files/path{path}", files={"content": ("f", data)})
        if r.status_code not in (200, 201):
            stop(f"رفع الملفات فشل ({r.status_code}): {r.text[:200]}")

    if not any(w.get("domain_name") == domain for w in r.json()):
        r = http.post(f"{api}/webapps/", data={"domain_name": domain, "python_version": "python313"})
        if r.status_code not in (200, 201):
            stop(f"معرفتش أعمل الموقع هناك ({r.status_code}): {r.text[:200]}")
    root = f"/home/{user}/pricebot"
    url = f"https://{domain}"
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp" if (ROOT / "tmp").is_dir() else None) as tmp:
        version = source(Path(tmp))
        put(f"{root}/bundle-{version}.zip", bundle(Path(tmp)))
    put(f"{root}/settings.json", json.dumps({
        **{k: env[k] for k in FROM_ENV if env.get(k)}, "ROLE": "backup", "RUNNER": "server", "WEBAPP_DIR": "", "CRAWL_MINUTES": "0",
        "DB_PATH": f"{root}/pricebot.db", "WORK_DIR": f"{root}/tmp", "BOOT_REPO": env.get("SYNC_REPO", ""),
        "SERVERS": env.get("SERVERS", "") or url, "SERVERS_FROM_ENV_FILE": "0", "PYTHONIOENCODING": "utf-8",
        "HTTPS_PROXY": "http://proxy.server:3128", "https_proxy": "http://proxy.server:3128"}).encode())
    put(f"/var/www/{domain.replace('.', '_').replace('-', '_')}_wsgi.py", WSGI.format(root=root, version=version).encode())
    http.patch(f"{api}/webapps/{domain}/", data={"force_https": "true"})
    r = http.post(f"{api}/webapps/{domain}/reload/")
    if r.status_code != 200:
        stop(f"الموقع مارضيش يقوم ({r.status_code}): {r.text[:200]}")
    say(f"✔ اترفعت النسخة {version}. بخليه يجيب الأسعار من GitHub (دقيقة تقريباً)...")

    import asyncio
    import os
    os.environ["BOT_TOKEN"] = env["BOT_TOKEN"]
    from pricebot import servers
    h = asyncio.run(servers.health(url, timeout=120))
    if h is None:
        stop("السيرفر الاحتياطي مش بيرد. افتح صفحة Web هناك وشوف Error log.")
    if h.get("empty") and not asyncio.run(servers.boot(url)):
        stop("مقدرش يجيب نسخة الأسعار من GitHub.")
    wait_ready(url, 3, "افتح صفحة Web هناك وشوف Error log.", version)
    add_server(url, main=False)
    say("\n🎉 النسخة الاحتياطية جاهزة: لو السيرفر الأساسي وقع هي اللي هترد لوحدها.")
    say("📌 مرة كل شهر افتح صفحة Web هناك ودوس الزرار الأصفر (Run until 1 month from today). هم بيبعتوا إيميل يفكّرك قبلها.")


if __name__ == "__main__":
    main()
