#!/bin/sh
# Monthly _trash purge (TrueNAS cron). Uses change time (-ctime), not modification time:
# the sorters keep mtimes when moving, so files moved into _trash still get the full
# 30-day grace period counted from when they were trashed.
set -eu

APP_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck disable=SC1091
set -a; . "$APP_DIR/.env"; set +a

for trash in "$MEDIA_ROOT"/music/_trash "$MEDIA_ROOT"/photos/_trash "$MEDIA_ROOT"/movies/_trash; do
  [ -d "$trash" ] || continue
  find "$trash" -type f -ctime +30 -delete
  find "$trash" -mindepth 1 -type d -empty -delete
done
