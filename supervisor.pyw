"""Keeps the bot running: starts it, restarts it if it stops, one copy only.

Started hidden at Windows logon (see install_autostart.ps1). Logs go to bot.log.
"""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOG = HERE / "bot.log"
PYTHON = Path(sys.executable).with_name("python.exe")   # console-less parent, real python for the bot
LOCK_PORT = 47653

# one copy only: two bots polling the same token make Telegram reject both
lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    lock.bind(("127.0.0.1", LOCK_PORT))
except OSError:
    sys.exit(0)

env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

while True:
    if LOG.exists() and LOG.stat().st_size > 5_000_000:
        LOG.replace(HERE / "bot.old.log")
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(f"\n=== supervisor: starting bot {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        log.flush()
        code = subprocess.call([str(PYTHON), "-m", "pricebot"], cwd=HERE, stdout=log,
                               stderr=subprocess.STDOUT, env=env, creationflags=flags)
        log.write(f"=== supervisor: bot exited with {code}, restarting in 30s ===\n")
    time.sleep(30)
