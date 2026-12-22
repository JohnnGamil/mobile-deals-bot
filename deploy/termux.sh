#!/data/data/com.termux/files/usr/bin/bash
# The bot on an old Android phone that stays plugged in (Termux + Termux:Boot from F-Droid).
#   1. copy your .env into the repository folder   2. bash deploy/termux.sh
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
[ -f .env ] || { echo "Put your .env in $DIR first (see deploy/README.md)"; exit 1; }
chmod 600 .env
pkg update -y
pkg install -y git python python-lxml python-cryptography matplotlib
python -m venv --system-site-packages venv
venv/bin/pip install -q "python-telegram-bot[job-queue]==21.*" httpx beautifulsoup4 tzdata
cat > run.sh <<RUN
#!/data/data/com.termux/files/usr/bin/bash
termux-wake-lock
cd "$DIR"
while true; do RUNNER=server venv/bin/python -m pricebot >> phone.log 2>&1; tail -c 2000000 phone.log > phone.tmp && mv phone.tmp phone.log; sleep 15; done
RUN
chmod +x run.sh
mkdir -p ~/.termux/boot
ln -sf "$DIR/run.sh" ~/.termux/boot/pricebot      # Termux:Boot starts it after a phone restart
echo "Start it with: ./run.sh &   (log: tail -f phone.log)"
