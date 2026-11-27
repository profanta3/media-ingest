#!/bin/sh
# Daily review digest (TrueNAS cron, e.g. 08:00, run as root or a user that can read the media
# datasets). Sends one Telegram message with counts per review queue, only if anything is waiting.
# No filenames or paths leave the box.
set -eu

APP_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# MEDIA_ROOT from .env, the bot token and chat ID from telegram.env (same file the sorters use)
# shellcheck disable=SC1091
set -a; . "$APP_DIR/.env"; . "$APP_DIR/telegram.env"; set +a

token=${MEDIA_INGEST_TELEGRAM_BOT_TOKEN:-}
chat_id=${MEDIA_INGEST_TELEGRAM_CHAT_ID:-}
[ -n "$token" ] && [ -n "$chat_id" ] || exit 0

count_entries() {  # top-level items, not counting the REASON.txt of loose files
  [ -d "$1" ] || { echo 0; return; }
  find "$1" -mindepth 1 -maxdepth 1 ! -name '*.REASON.txt' ! -name '.*' | wc -l | tr -d ' '
}
count_files() {    # photos/_review has bucket folders (no-date/, unknown-type/)
  [ -d "$1" ] || { echo 0; return; }
  find "$1" -type f ! -name '.*' | wc -l | tr -d ' '
}

music=$(count_entries "$MEDIA_ROOT/music/_review")
movies=$(count_entries "$MEDIA_ROOT/movies/_review")
photos=$(count_files "$MEDIA_ROOT/photos/_review")
total=$((music + movies + photos))

[ "$total" -gt 0 ] || exit 0

# The URL (with the bot token) goes in via stdin config (-K -), so it never shows up in `ps`.
printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$token" |
  curl -fsS -m 15 -K - \
    --data-urlencode "chat_id=$chat_id" \
    --data-urlencode "text=media-ingest review digest: music $music, photos $photos, movies $movies waiting." \
    >/dev/null
