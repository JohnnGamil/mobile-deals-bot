#!/bin/sh
# Keeps the bot running inside its container: a free plan restarts a stopped container only a few times.
# Asked to stop (a new version is going up), it lets the bot finish and leaves.
bot=
trap 'kill -TERM "$bot" 2>/dev/null; wait "$bot"; exit 0' TERM INT
while :; do
  python -m pricebot.server &
  bot=$!
  wait "$bot"
  echo "run.sh: the bot ended ($?), starting it again in 10 s"
  sleep 10 &
  bot=$!
  wait "$bot"
done
