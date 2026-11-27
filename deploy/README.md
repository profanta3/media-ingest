# deploy/

Deployment files for the TrueNAS Custom App. This directory mirrors the apps dataset
`/mnt/tank/apps/media-ingest/`. Background and reasoning: [low-level plan](../docs/media_library_auto_sorting_low_level_plan.md), sections 2, 3 and 6.

| File | Purpose |
| --- | --- |
| `custom-app.yaml` | Paste into Apps → Discover → Custom App → Install via YAML |
| `compose.yaml` | The stack: `music-sorter`, `radarr`, `radarr-inbox`, `photo-sorter` |
| `.env.example` | Template for `.env`: media root, image tags, `TZ` (compose interpolation only, nothing secret) |
| `telegram.env.example` | Template for `telegram.env`: bot token and chat ID, loaded via `env_file` by the three sorters |
| `radarr.env.example` | Template for `radarr.env`: Radarr API key, loaded via `env_file` by `radarr-inbox` only |
| `beets/config.yaml` | beets config for `music-sorter` (mounted at `/config`) |
| `scripts/review-digest.sh` | Daily cron: Telegram digest of the three `_review/` queues |
| `scripts/trash-purge.sh` | Monthly cron: purge `_trash/` after 30 days |
| `.gitignore` | Keeps `.env`, `telegram.env`, `radarr.env` and runtime state (beets DB, Radarr config, logs) out of git if this directory is tracked |

## Deploy

From a checkout on the TrueNAS host (adjust the target if your pool isn't `tank`):

```sh
APP=/mnt/tank/apps/media-ingest
rsync -a --exclude .gitignore --exclude README.md deploy/ "$APP/"
for f in .env telegram.env radarr.env; do cp -n "$APP/$f.example" "$APP/$f"; done
chmod 600 "$APP"/telegram.env "$APP"/radarr.env                  # then edit all three
mkdir -p "$APP"/{beets,radarr,photo-sorter/logs}
chown -R 568:568 "$APP"/{beets,radarr,photo-sorter}
chmod +x "$APP"/scripts/*.sh
```

`rsync` without `--delete` never removes the runtime state already in `$APP` (`beets/library.db`, `radarr/`, logs). `cp -n` never overwrites existing env files.

1. Fill in the env files. All three must exist, or compose refuses to start; leaving a value empty is fine.
   - `.env`: `MEDIA_ROOT`, pinned `INGEST_IMAGE` and `RADARR_IMAGE`.
   - `telegram.env`: bot token and chat ID (how to get them is in the file). Leave them empty to turn alerts off.
   - `radarr.env`: the API key only exists after Radarr's first start. Deploy with it empty (`radarr-inbox` will refuse to start until then), copy the key from Radarr → Settings → General, then redeploy the app.
2. If your pool isn't `tank`, change the path in `custom-app.yaml` before you paste it.
3. Check the stack: `docker compose -f "$APP/compose.yaml" config` shows the fully interpolated result. It includes the values from the env files, so don't paste its output anywhere.
4. Cron jobs (System → Advanced → Cron Jobs): `$APP/scripts/review-digest.sh` daily at 08:00 and `$APP/scripts/trash-purge.sh` monthly.

## Interactive beets

```sh
docker exec -it ix-media-ingest-music-sorter-1 media-ingest beet import /music/_review/<album>
```

Check the container name with `docker ps --format '{{.Names}}' | grep music-sorter`.
