#!/bin/bash
# Re-render the /class-chat Messages photo attachments from the HTML sources.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SHOTS="$ROOT/scripts/class_chat_shots"
OUT="$ROOT/static/class-chat"
port=9340
for name in whatsapp imessage flyer; do
  dir="/tmp/chrome-shot-$name-$$"
  mkdir -p "$dir" "$OUT"
  port=$((port + 1))
  timeout 18 google-chrome --headless=new --disable-gpu --no-sandbox --hide-scrollbars \
    --remote-debugging-port="$port" \
    --user-data-dir="$dir" \
    --force-device-scale-factor=2 \
    --window-size=390,448 \
    --virtual-time-budget=2500 \
    --screenshot="$OUT/shot-$name.png" \
    "file://$SHOTS/$name.html"
  rm -rf "$dir"
  echo "wrote $OUT/shot-$name.png"
done
