# media-ingest

Lightweight Python inbox sorters for self-hosted media libraries, packaged as a single Docker image with three CLI subcommands:

- `media-ingest photos` — Sorts photos and videos using `exiftool` into `RAW/`, `PROCESSED/`, and `VIDEO/` date trees (`YYYY/MM/DD/YYYY-MM-DD-HHMMSS-<hash8>.<ext>`), pairs sidecars (`.xmp`, `.pp3`, `.dop`), writes recovered dates back without clobbering existing XMP edits, and routes duplicates to `_trash/duplicates/` and undated/unknown files to `_review/`.
- `media-ingest music` — Imports one album folder (or one loose track, as a single) at a time with a pinned, headless beets (`beet import -q`): strong MusicBrainz matches are moved, tagged, and renamed into the library; weak matches, duplicates, and errors go to `_review/` with a `REASON.txt`. Folder- or file-name hints: `mbid-<id>`, `[asis]`, `[singles]` (or a folder named `singles`). Singles folders (`singles/`, `singles [asis]/`) are permanent drop folders: each track is imported on its own (nested subfolders included, no need to flatten) and the folder stays in `_inbox`. Collections of albums (`Old Collection/Artist/Album/…`) can be dropped as they are: every album in them is imported, reviewed, and counted separately; multi-disc albums (`CD1`, `Disc 2`, …) stay together. Music without an official release (e.g. YouTube originals): put `Artist - Title` files into `singles [asis]/`; they land in `Unmatched/Singles/Artist/Title`. `media-ingest beet …` runs any beets command against the same beets config.
- `media-ingest movies` — Watches a movie inbox, resolves titles via Radarr `/api/v3` (with `tmdbid-123` / `{tmdb-123}` override support), adds the movie unmonitored, triggers `ManualImport`, and routes ambiguous or failed imports to `_review/` with a `REASON.txt`.

## Configuration

Each sorter creates the folders it writes to (inbox, review, trash, …) at startup and before every run, and stops with a clear message listing the paths if one isn't writable.

All settings live in `src/media_ingest/config.py` (pydantic-settings) and are read from environment variables only, with no `.env` file (names are case-insensitive; empty values fall back to defaults). In deployment, compose supplies them: settings inline, secrets via `env_file` (see [deploy/](deploy/)). Variables are namespaced per service, so all three can share one environment. Background: [docs/configuration_refactor.md](docs/configuration_refactor.md).

**Shared**

| Variable | Default |
|---|---|
| `TZ` | `Europe/Berlin` |
| `MEDIA_INGEST_TELEGRAM_BOT_TOKEN` | _(empty = alerts off)_ |
| `MEDIA_INGEST_TELEGRAM_CHAT_ID` | _(empty = alerts off)_, e.g. `-1001234567890` for a group |
| `MEDIA_INGEST_TELEGRAM_PROGRESS` | `true`: one message per run with a progress bar, edited while items are processed |

**Music** (`MEDIA_INGEST_MUSIC_…`). Library path, matching, and plugins are set in beets' own `<BEETS_DIR>/config.yaml`.

| Variable | Default |
|---|---|
| `MEDIA_INGEST_MUSIC_INBOX` | `/music/_inbox` |
| `MEDIA_INGEST_MUSIC_REVIEW` | `/music/_review` |
| `MEDIA_INGEST_MUSIC_TRASH` | `/music/_trash` (import leftovers go to `leftovers/`) |
| `MEDIA_INGEST_MUSIC_BEETS_DIR` | `/config` (passed to beets as `BEETSDIR`) |
| `MEDIA_INGEST_MUSIC_INTERVAL` | `300` |
| `MEDIA_INGEST_MUSIC_SETTLE` | `300` |
| `MEDIA_INGEST_MUSIC_IMPORT_TIMEOUT` | `1800` (seconds per album) |
| `MEDIA_INGEST_MUSIC_DRY_RUN` | `false` |
| `MEDIA_INGEST_MUSIC_INBOX_FOLDERS` | `["singles", "singles [asis]"]` (JSON list): drop folders created inside the inbox; `[]` for none |

**Photos** (`MEDIA_INGEST_PHOTOS_…`)

| Variable | Default |
|---|---|
| `MEDIA_INGEST_PHOTOS_INBOX` | `/photos/_inbox` |
| `MEDIA_INGEST_PHOTOS_LIBRARY` | `/photos/library` |
| `MEDIA_INGEST_PHOTOS_REVIEW` | `/photos/_review` |
| `MEDIA_INGEST_PHOTOS_TRASH` | `/photos/_trash` |
| `MEDIA_INGEST_PHOTOS_LOGS` | `/logs` |
| `MEDIA_INGEST_PHOTOS_PROCESSED_TREE` | `PROCESSED` |
| `MEDIA_INGEST_PHOTOS_MODE` | `move` (anything else = plan only) |
| `MEDIA_INGEST_PHOTOS_INTERVAL` | `300` |
| `MEDIA_INGEST_PHOTOS_SETTLE` | `300` |
| `MEDIA_INGEST_PHOTOS_ALLOW_MTIME_FALLBACK` | `false` |

**Movies** (`MEDIA_INGEST_MOVIES_…`)

| Variable | Default |
|---|---|
| `MEDIA_INGEST_MOVIES_RADARR_URL` | `http://radarr:7878` |
| `MEDIA_INGEST_MOVIES_RADARR_API_KEY` | **required** |
| `MEDIA_INGEST_MOVIES_INBOX` | `/movies/_inbox` |
| `MEDIA_INGEST_MOVIES_REVIEW` | `/movies/_review` |
| `MEDIA_INGEST_MOVIES_ROOT` | `/movies/library` |
| `MEDIA_INGEST_MOVIES_QUALITY_PROFILE_ID` | `1` |
| `MEDIA_INGEST_MOVIES_INTERVAL` | `300` |
| `MEDIA_INGEST_MOVIES_SETTLE` | `600` |
| `MEDIA_INGEST_MOVIES_DRY_RUN` | `false` |

## Local Development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,music]"   # the music extra pulls in the pinned beets
ruff check src tests
pytest -v
```

### Trying real files

`scripts/try-local.sh` runs a sorter on copies of real files with the actual Docker image (same exiftool, beets, `fpcalc`, and ffmpeg as on TrueNAS) and `deploy/beets/config.yaml`, then prints where everything ended up, any `REASON.txt`, and the photo CSV log. Inputs are copied into a temporary `_inbox` as given, so a loose file stays loose and a folder keeps its name (`singles/`, `Album [asis]`, ...). Originals are never modified; music runs query MusicBrainz and AcoustID.

```bash
scripts/try-local.sh "path/to/Artist - Title.mp3"       # loose file → single
scripts/try-local.sh "path/to/1993 - Album"              # album folder
scripts/try-local.sh --plan path/to/DSCF0837.RAF         # photos, CSV report only
scripts/try-local.sh --no-build --keep path/to/singles   # reuse image, keep the temp dir
```

## Docker Usage

```bash
docker build -t media-ingest:local .
docker run --rm media-ingest:local --help
```

In TrueNAS `compose.yaml`, point all three services at the published GHCR image and override `command` (ready-to-use stack in [deploy/](deploy/), see [deploy/README.md](deploy/README.md)):

- `command: ["music"]`
- `command: ["photos"]`
- `command: ["movies"]`

## Publishing to GHCR

The image is built and pushed only for a semver tag on a commit that is on `main`:

```bash
git switch main && git pull
git tag v0.1.0 && git push origin v0.1.0
```

`.github/workflows/release.yml` then runs `ruff` and `pytest` and pushes `ghcr.io/<owner>/<repo>:0.1.0` (plus `0.1` and `sha-<commit>`). A tag on a commit that isn't on `main` fails the run. Pushes to `main` and pull requests only run the tests and build no image.
