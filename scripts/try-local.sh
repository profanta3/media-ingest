#!/usr/bin/env bash
# Try the sorters locally on copies of real files, using the actual media-ingest image
# (same exiftool/beets/fpcalc/ffmpeg as on TrueNAS) and deploy/beets/config.yaml.
#
#   scripts/try-local.sh [--music|--photos] [--plan] [--no-build] [--keep] PATH...
#
# PATH can be files or folders; they are copied into a fresh temporary _inbox exactly as
# given (a loose file stays loose, a folder keeps its name, e.g. singles/ or "Album [asis]").
# Music or photos is detected from file extensions unless --music/--photos is given.
# Your originals are never modified. Music runs query MusicBrainz and AcoustID.
#
#   --plan      photos only: MEDIA_INGEST_PHOTOS_MODE=plan (CSV report only, nothing moved)
#   --no-build  reuse the existing media-ingest:local image
#   --keep      keep the temporary directory and print its path
set -euo pipefail

REPO=$(cd -- "$(dirname -- "$0")/.." && pwd)
IMAGE=media-ingest:local

# Keep in sync with AUDIO_EXTS in music.py and RAW/PROCESSED/VIDEO_EXTS in photos.py.
AUDIO_EXTS="mp3 flac m4a aac alac ogg oga opus wav aif aiff ape wv wma mpc dsf dff"
PHOTO_EXTS="cr2 cr3 crw nef nrw arw srf sr2 raf orf rw2 dng pef srw x3f iiq 3fr
  jpg jpeg png heic heif tif tiff webp avif gif mp4 mov m4v avi mts m2ts 3gp"

kind="" plan=false build=true keep=false paths=()
usage() { sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [ $# -gt 0 ]; do
  case $1 in
    --music) kind=music ;;
    --photos) kind=photos ;;
    --plan) plan=true ;;
    --no-build) build=false ;;
    --keep) keep=true ;;
    -h|--help) usage ;;
    -*) echo "unknown option: $1" >&2; usage 2 ;;
    *) [ -e "$1" ] || { echo "not found: $1" >&2; exit 2; }; paths+=("$1") ;;
  esac
  shift
done
[ ${#paths[@]} -gt 0 ] || usage 2

has_ext() {  # has_ext PATH "ext list": PATH is, or (folder) contains, a file with one of the exts
  local path=$1 ext
  for ext in $2; do
    if [ -d "$path" ]; then
      [ -n "$(find "$path" -type f -iname "*.$ext" -print -quit)" ] && return 0
    else
      case ${path,,} in *."$ext") return 0 ;; esac
    fi
  done
  return 1
}

if [ -z "$kind" ]; then
  for p in "${paths[@]}"; do
    if has_ext "$p" "$AUDIO_EXTS"; then k=music
    elif has_ext "$p" "$PHOTO_EXTS"; then k=photos
    else echo "can't tell whether '$p' is music or photos; pass --music or --photos" >&2; exit 2
    fi
    if [ -n "$kind" ] && [ "$k" != "$kind" ]; then
      echo "mixed music and photo inputs; run them separately or pass --music/--photos" >&2; exit 2
    fi
    kind=$k
  done
fi

if $build; then
  echo "Building $IMAGE ..."
  docker build -q -t "$IMAGE" "$REPO" >/dev/null
fi

T=$(mktemp -d "${TMPDIR:-/tmp}/media-ingest-try.XXXXXX")
if $keep; then echo "Keeping $T"; else trap 'rm -rf "$T"' EXIT; fi

# Run as the current user (the image defaults to 568) so it can write to $T.
run=(docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp)

if [ "$kind" = music ]; then
  root=$T/music
  mkdir -p "$T/beets" "$root/_inbox"
  cp "$REPO/deploy/beets/config.yaml" "$T/beets/"
  cp -r "${paths[@]}" "$root/_inbox/"
  echo "Running music sorter on: ${paths[*]}"
  "${run[@]}" -e MEDIA_INGEST_MUSIC_SETTLE=0 \
    -v "$T/beets:/config" -v "$root:/music" "$IMAGE" music --once 2>&1 | grep -v "database backup" || true
else
  root=$T/photos
  mkdir -p "$root/_inbox" "$T/logs"
  cp -r "${paths[@]}" "$root/_inbox/"
  mode=move; $plan && mode=plan
  echo "Running photo sorter (mode=$mode) on: ${paths[*]}"
  "${run[@]}" -e MEDIA_INGEST_PHOTOS_SETTLE=0 -e MEDIA_INGEST_PHOTOS_MODE=$mode \
    -v "$root:/photos" -v "$T/logs:/logs" "$IMAGE" photos --once
fi

echo
echo "=== Result (under $kind/)"
(cd "$root" && find . -type f ! -path './_review/*REASON.txt' | sed 's|^\./||' | sort)

if [ -n "$(find "$root/_inbox" -mindepth 1 -type d -print -quit)" ]; then
  echo
  echo "=== Folders still in _inbox (singles folders stay)"
  (cd "$root/_inbox" && find . -mindepth 1 -type d | sed 's|^\./|_inbox/|' | sort)
fi

# Only review items: an old REASON.txt that came along in an input folder ends up in _trash.
[ -d "$root/_review" ] && find "$root/_review" -type f -name '*REASON.txt' -print0 | sort -z |
while IFS= read -r -d '' reason; do
  echo
  echo "=== ${reason#"$root"/}"
  cat "$reason"
done

if [ "$kind" = photos ] && compgen -G "$T/logs/*.csv" >/dev/null; then
  echo
  echo "=== CSV log"
  cat "$T"/logs/*.csv
fi
