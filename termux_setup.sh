#!/data/data/com.termux/files/usr/bin/bash
# One-time setup of the price bot on an Android phone (Termux).
# In Termux:  curl -fsSL https://raw.githubusercontent.com/JohnnGamil/mobile-deals-bot/main/termux_setup.sh | bash
set -e
pkg update -y && pkg upgrade -y
pkg install -y python git
cd ~
[ -d mobile-deals-bot ] && (cd mobile-deals-bot && git pull) || git clone https://github.com/JohnnGamil/mobile-deals-bot.git
cd mobile-deals-bot
pip install "python-telegram-bot[job-queue]==21.*" httpx beautifulsoup4 tzdata
if [ ! -f .env ]; then
  cp .env.example .env
  echo
  read -r -p "Paste the bot token from BotFather: " tok < /dev/tty
  sed -i "s|^BOT_TOKEN=.*|BOT_TOKEN=$tok|" .env
  read -r -p "GitHub token for the heartbeat (Enter to skip): " gh < /dev/tty
  [ -n "$gh" ] && printf 'GH_TOKEN=%s\nGH_REPO=JohnnGamil/mobile-deals-bot\n' "$gh" >> .env
fi
# start automatically when the phone boots (needs the Termux:Boot app, opened once)
mkdir -p ~/.termux/boot
cat > ~/.termux/boot/pricebot.sh <<'BOOT'
#!/data/data/com.termux/files/usr/bin/bash
termux-wake-lock
cd ~/mobile-deals-bot
while true; do git pull -q || true; python -m pricebot >> bot.log 2>&1; sleep 30; done
BOOT
chmod +x ~/.termux/boot/pricebot.sh
echo "Done. Starting the bot now (keep the phone on the charger)."
nohup ~/.termux/boot/pricebot.sh > /dev/null 2>&1 &
