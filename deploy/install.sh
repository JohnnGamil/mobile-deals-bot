#!/usr/bin/env bash
# The bot on an always-on Linux server (Oracle Always Free, Google e2-micro, Azure for Students... Ubuntu or Debian).
#   1. copy your .env next to this script's repository folder (never commit it)
#   2. bash deploy/install.sh
# Run it again any time to update to the latest version.
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
[ -f .env ] || { echo "Put your .env in $DIR first (see deploy/README.md)"; exit 1; }
chmod 600 .env
for need in BOT_TOKEN SYNC_REPO SYNC_TOKEN GH_TOKEN GH_REPO; do
  grep -qE "^$need=.+" .env || { echo "$need is missing in .env (see deploy/README.md)"; exit 1; }
done
sudo apt-get update -q
sudo apt-get install -y -q git python3 python3-venv python3-pip
# small machines (1 GB): the hourly export of the whole catalogue needs room to breathe
if [ "$(free -m | awk '/^Mem/{print $2}')" -lt 2500 ] && ! swapon --show | grep -q .; then
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi
git pull --ff-only || true
python3 -m venv venv
venv/bin/pip install -q --upgrade pip
venv/bin/pip install -q -r requirements.txt
sudo tee /etc/systemd/system/pricebot.service >/dev/null <<UNIT
[Unit]
Description=Price bot (Telegram)
After=network-online.target
Wants=network-online.target

[Service]
User=$(id -un)
WorkingDirectory=$DIR
Environment=RUNNER=server PYTHONUNBUFFERED=1
ExecStart=$DIR/venv/bin/python -m pricebot
Restart=always
RestartSec=15

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable pricebot
sudo systemctl restart pricebot
echo "Running. Follow it with: journalctl -u pricebot -f"
