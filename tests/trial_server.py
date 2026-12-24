"""A trial of the free servers' setup, run by GitHub on a machine as small as theirs (server-trial.yml).

    python tests/trial_server.py container     the Docker image with 0.5 GB and one processor, as on Railway
    python tests/trial_server.py small         what is uploaded to PythonAnywhere, in one process without threads
    python tests/trial_server.py commands      the Railway CLI still has the options deploy/railway.py uses

Telegram is the stand-in from fake_telegram.py. The log is public: it holds times and sizes, never a message.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
TG, A, B = "http://127.0.0.1:8099", "http://127.0.0.1:8080", "http://127.0.0.1:8102"
QUESTIONS = ["/start", "سامسونج a57", "ايفون 17 برو ماكس 256", "ثلاجة 20000", "غسالة", "/top", "/week", "/drops", "/status"]


def get(url, data=None, timeout=60):
    r = urllib.request.Request(url, json.dumps(data).encode() if data is not None else None,
                               {"Content-Type": "application/json"} if data is not None else {})
    with urllib.request.urlopen(r, timeout=timeout) as x:
        return json.loads(x.read() or b"null")


def say(*a):
    print(re.sub(r"\d{8,}", "#", " ".join(map(str, a))), flush=True)


def ask(text, chat=1, wait=60):
    """Seconds until the bot's answer, or None."""
    n, t = get(TG + "/state")["sent"], time.time()
    get(TG + "/say", {"text": text, "chat": chat})
    while time.time() - t < wait:
        for x in get(f"{TG}/sent?after={n}"):
            if str(x["chat"]) == str(chat) and x["method"] != "sendChatAction" and not (x["text"] or "").startswith("⏳"):
                return round(x["at"] - t, 2)
        time.sleep(0.05)
    return None


def round_of(title):
    took = {q: ask(q) for q in QUESTIONS}
    say(f"{title}:", ", ".join(f"{q} {s}s" for q, s in took.items()))
    return took


def ready(base, limit=300):
    t, first = time.time(), None
    while time.time() - t < limit:
        try:
            h = get(base + "/health", timeout=30)
            first = first or round(time.time() - t, 1)
            if h["ready"]:
                return first, round(time.time() - t, 1), h
        except Exception:
            pass
        time.sleep(0.3)
    raise SystemExit("not ready: " + base)


def sh(*args):
    return subprocess.run(args, capture_output=True, text=True).stdout.strip()


def container():
    def inside(path):
        return sh("docker", "exec", "bot", "cat", "/sys/fs/cgroup/" + path)

    def use():
        stat = dict(x.split() for x in inside("memory.stat").splitlines())
        cpu = int(inside("cpu.stat").split()[1]) / 1e6
        mb = lambda v: round(int(v) / 1e6)
        return {"mem": mb(inside("memory.current")), "anon": mb(stat["anon"]), "file": mb(stat["file"]),
                "peak": mb(inside("memory.peak")), "cpu_s": round(cpu, 1),
                "killed": dict(x.split() for x in inside("memory.events").splitlines())["oom_kill"]}

    env = {"TELEGRAM_API": TG, "PUBLIC_URL": A, "SERVERS": A, "BOOT_REPO": "JohnnGamil/mobile-deals-bot", "BUDGET_USD": "5",
           "BUDGET_START": "2026-12-24", "CRAWL_FIRST_S": "150", "STORE_BUDGET": "100", "OWNER_CHAT_ID": "1", "BOT_TOKEN": os.environ["BOT_TOKEN"],
           "BOT_CONTACT": os.getenv("BOT_CONTACT", "")}
    subprocess.run(["docker", "run", "-d", "--name", "bot", "--memory", "512m", "--memory-swap", "512m", "--cpus", "1",
                    "--network", "host", "-v", "bot:/data", *[x for k in env for x in ("-e", k)], "pricebot"],
                   env={**os.environ, **env}, check=True, stdout=subprocess.DEVNULL)
    first, up, h = ready(A)
    say(f"empty disk: /health after {first}s, ready after {up}s;", use())
    say("disk:", sh("docker", "exec", "bot", "du", "-sm", "/data", "/tmp"))
    round_of("before the lists are made")
    time.sleep(max(0, 75 - 0))
    round_of("with the lists")
    calm = use()
    say("at rest:", calm)
    say("waiting for the crawl")
    logs = lambda: subprocess.run(["docker", "logs", "bot"], capture_output=True, text=True).stderr
    while "crawl" not in sh("docker", "top", "bot"):
        time.sleep(1)
    t0, before, slow, n, top = time.time(), use(), [], 0, 0
    while "pricebot.worker" in sh("docker", "top", "bot") and time.time() - t0 < 1500:
        q = QUESTIONS[n % len(QUESTIONS)]
        s = ask(q)
        n += 1
        slow.append((s if s is not None else 99, q))
        now = use()
        top = max(top, now["anon"])
        time.sleep(4)
    took, after = time.time() - t0, use()
    say(f"the crawl: {took / 60:.1f} min, {after['cpu_s'] - before['cpu_s']:.0f} s of processor, highest memory {top} MB (own), "
        f"{after['peak']} MB (with cache), killed {after['killed']}")
    slow.sort(reverse=True)
    say(f"{n} questions during the crawl, slowest:", slow[:6], "middle:", slow[len(slow) // 2])
    time.sleep(70)
    rest = use()
    say("a minute later:", rest, "health:", {k: v for k, v in get(A + "/health").items() if k in ("spent", "up", "resting")})
    hours = 730
    minutes = took / 60
    say("a month at this rate (a crawl an hour): $%.2f = memory $%.2f + processor $%.2f" % (
        (m := (rest["mem"] * (60 - minutes) + (rest["mem"] + top) * minutes) / 60 / 1000 * 10)
        + (c := (after["cpu_s"] - before["cpu_s"] + 30) * hours / 60 * 0.000463), m, c))
    t = time.time()
    subprocess.run(["docker", "restart", "-t", "30", "bot"], stdout=subprocess.DEVNULL)
    say(f"stopped and started in {time.time() - t:.1f}s, ready after", ready(A)[1], "s more")
    round_of("after a restart")
    lines = [x for x in logs().splitlines() if re.search(r" (INFO|WARNING|ERROR) |^(Traceback|  File|run\.sh|[\w.]+(Error|Exception|Warning)\b)", x)]
    say("\n".join(x[:230] for x in lines[-120:]))
    say("at the stand-in:", get(TG + "/state")["sent"], "messages")
    whole = sh("docker", "exec", "bot", "python", "-c", "import sqlite3; print(sqlite3.connect('/data/pricebot.db').execute('PRAGMA quick_check').fetchone()[0])")
    bad = sum(" ERROR " in x or "can't be read" in x or x.startswith("Traceback") for x in lines)
    silent = sum(s == 99 for s, _ in slow)
    say(f"the database is whole: {whole}; errors in the log: {bad}; questions without an answer: {silent}")
    if whole != "ok" or bad or silent:
        raise SystemExit("the trial failed")


def small():
    """One process, one request at a time, no threads, and only the addresses the host allows."""
    sys.path.insert(0, str(HERE.parent))
    allowed = ("api.telegram.org", ".github.com", ".githubusercontent.com", ".github.io")
    runner = f"""
import sys, threading, socket
def no(self): raise RuntimeError("no threads on this host")
threading.Thread.start = no
real = socket.getaddrinfo
def look(host, *a, **k):
    if not str(host).endswith({allowed!r}) and host not in ("127.0.0.1", "localhost"): raise OSError("not on the host's list: " + str(host))
    return real(host, *a, **k)
socket.getaddrinfo = look
from wsgiref.simple_server import make_server, WSGIRequestHandler
WSGIRequestHandler.log_message = lambda *a: None
from wsgi import application
make_server("127.0.0.1", 8102, application).serve_forever()
"""
    root = Path("/tmp/small")
    root.mkdir(exist_ok=True)
    env = {**os.environ, "TELEGRAM_API": TG, "SERVERS": B, "BOOT_REPO": "JohnnGamil/mobile-deals-bot", "OWNER_CHAT_ID": "1",
           "DB_PATH": "/tmp/small/pricebot.db", "WORK_DIR": "/tmp/small/tmp", "SERVERS_FROM_ENV_FILE": "0"}
    # what deploy/pythonanywhere.py uploads, on a Python that only has what that host comes with
    sys.path.insert(0, str(HERE.parent / "deploy"))
    import pythonanywhere as pa
    version = pa.source(Path("/tmp/source"))
    packed = pa.bundle(Path("/tmp/source"))
    (root / f"bundle-{version}.zip").write_bytes(packed)
    (root / "settings.json").write_text(json.dumps({"ROLE": "backup", "RUNNER": "server", "WEBAPP_DIR": "", "CRAWL_MINUTES": "0"}))
    (root / "wsgi.py").write_text(pa.WSGI.format(root=str(root), version=version))
    say(f"the upload: {len(packed) / 1e6:.1f} MB")
    p = subprocess.Popen(["/tmp/host/bin/python", "-c", runner], cwd="/tmp", env={**env, "PYTHONPATH": str(root)})
    time.sleep(6)
    os.environ.update(env)
    import asyncio
    from pricebot import servers
    t = time.time()
    say("before:", {k: v for k, v in get(B + "/health").items() if k in ("ready", "empty", "role")})
    say("started from the shared copy:", asyncio.run(servers.boot(B)), f"{time.time() - t:.1f}s")
    t = time.time()
    h = get(B + "/health")
    say("ready:", h["ready"], f"{time.time() - t:.1f}s")
    import telegram
    ref = servers.Referee(telegram.Bot(os.environ["BOT_TOKEN"], base_url=TG + "/bot"))
    asyncio.run(ref.look())
    say("Telegram delivers to it:", ref.active == B, "main:", ref.main)
    round_of("first time")
    round_of("second time")
    say("memory:", re.findall(r"VmRSS:\s+(\d+) kB", Path(f"/proc/{p.pid}/status").read_text()), "kB; disk:", sh("du", "-sm", "/tmp/small"))
    p.terminate()


def commands():
    """The Railway CLI has every option deploy/railway.py uses, and says so when nobody is signed in."""
    sys.path.insert(0, str(HERE.parent / "deploy"))
    import railway
    t = time.time()
    out = railway.cli("--version")
    say("CLI:", (out.stdout or out.stderr).strip()[:80], f"{time.time() - t:.0f}s")
    bad = []
    who = railway.cli("whoami")
    say("whoami when signed out:", who.returncode, (who.stderr or who.stdout).strip()[:120])
    if who.returncode == 0:
        bad.append("whoami")
    for command, options in {"login": [], "api": ["--file", "--variables", "--compact"],
                             "up": ["--path-as-root", "--ci", "--project", "-p,", "--service", "-s,", "--environment", "-e,", "--message", "-m,"]}.items():
        text = railway.cli(command, "--help").stdout
        missing = [o for o in options if o not in text]
        say(command, "is there" if text else "IS MISSING", "| without:", missing or "nothing missing")
        if missing or not text:
            bad.append(command)
            say(text[:3000])
    if bad:
        raise SystemExit("the CLI changed: " + ", ".join(bad))


if __name__ == "__main__":
    if sys.argv[1] == "commands":
        commands()
        sys.exit()
    sys.path.insert(0, str(HERE))
    import fake_telegram
    threading.Thread(target=fake_telegram.main(8099).serve_forever, daemon=True).start()
    container() if sys.argv[1] == "container" else small()
