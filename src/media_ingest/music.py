"""Music inbox sorter backed by beets.

Each settled top-level entry in the inbox is imported with one headless `beet import`
run (quiet mode: strong matches are imported, weak matches are skipped). Whatever
audio is still in the inbox afterwards goes to the review folder with a REASON.txt.

beets runs in a child process on purpose: its configuration and plugin registry are
process-global, so repeated in-process imports in a long-running loop would stack up
config sources and plugin listeners. The child uses the beets installed alongside this
package (`python -m beets`), so the pinned version is always the one that runs.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from media_ingest.common import Progress, SettleTracker, run_polling_loop, send_alert
from media_ingest.config import MusicSettings

AUDIO_EXTS = {
    ".mp3", ".flac", ".m4a", ".aac", ".alac", ".ogg", ".oga", ".opus", ".wav",
    ".aif", ".aiff", ".ape", ".wv", ".wma", ".mpc", ".dsf", ".dff",
}
MBID_RE = re.compile(
    r"mbid[-=]([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.IGNORECASE
)
ASIS_TOKEN = "[asis]"
SINGLES_TOKEN = "[singles]"
# Folder names that mean "import each track on its own" without needing the [singles] token.
SINGLES_FOLDER_NAMES = {"singles", "single"}
# yt-dlp's default filename suffix " [<11-char video ID>]"
YTDLP_ID_RE = re.compile(r"\s*\[[A-Za-z0-9_-]{11}\]$")
OUTPUT_TAIL_LINES = 40
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
# Lines of `beet -v import` output that explain a decision (candidates and their distances,
# duplicates, skips, errors). The rest of the verbose log (plugin events etc.) is noise.
RELEVANT_LINE_RE = re.compile(
    r"^(Search terms:|Candidate:|Success\. Distance:|Duplicate\.|Skipping|No candidates"
    r"|found duplicates|default action for duplicates)"
    r"|error|Error|Traceback|timed out"
)


@dataclass(frozen=True)
class ImportResult:
    returncode: int
    output: str


Importer = Callable[[MusicSettings, list[str]], ImportResult]


def find_audio_files(entry: Path) -> list[Path]:
    if entry.is_file():
        return [entry] if entry.suffix.lower() in AUDIO_EXTS else []
    return sorted(p for p in entry.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS)


def import_args(entry: Path, singleton: bool = False) -> list[str]:
    """Build `beet import` arguments, honouring hints in the folder or file name.

    - `mbid-<uuid>`: look up exactly this MusicBrainz release (or recording, for singles)
    - `[asis]`: import with existing tags, no autotagging (lands under `Unmatched/`)
    - `[singles]`, or a folder named just `singles`/`single`: import tracks individually
    A loose file is always imported as a single (`singleton=True`).
    """
    name = entry.name
    # -q: never prompt; -m: move so success empties the inbox; -I: a re-dropped
    # folder with a previously seen path must not be skipped silently.
    args = ["import", "-q", "-m", "-I"]
    lowered = name.lower()
    if ASIS_TOKEN in lowered:
        args.append("-A")
    elif m := MBID_RE.search(name):
        args += ["-S", m.group(1)]
    bare_name = lowered.replace(ASIS_TOKEN, "").strip()
    if singleton or SINGLES_TOKEN in lowered or bare_name in SINGLES_FOLDER_NAMES:
        args.append("-s")
    args.append(str(entry))
    return args


def tags_from_filename(path: Path) -> tuple[str, str]:
    """(artist, title) guessed from "Artist - Title[ [ytID]].ext"; artist may be empty."""
    stem = YTDLP_ID_RE.sub("", path.stem).strip()
    artist, sep, title = stem.partition(" - ")
    if not sep or not title.strip():
        return "", stem
    return artist.strip(), title.strip()


def fill_missing_tags_from_filenames(entry: Path) -> None:
    """Fill empty artist/title tags from the filename before an [asis] import.

    beets' fromfilename plugin only runs while autotagging, which [asis] skips, so untagged
    files (typical for YouTube downloads) would otherwise import with empty artist/title.
    Existing tags are never overwritten.
    """
    from mediafile import FileTypeError, MediaFile, UnreadableFileError

    for path in find_audio_files(entry):
        try:
            media = MediaFile(str(path))
        except (FileTypeError, UnreadableFileError, OSError):
            continue  # beets will report it
        artist, title = tags_from_filename(path)
        changed = False
        if not media.title and title:
            media.title, changed = title, True
        if not media.artist and artist:
            media.artist, changed = artist, True
        if changed:
            media.save()
            print(f"[tags] {path.name}: artist={media.artist!r} title={media.title!r}")


def beets_env(cfg: MusicSettings) -> dict[str, str]:
    """Environment for a beets child process: config dir (and its state) comes from settings."""
    return {**os.environ, "BEETSDIR": str(cfg.beets_dir)}


def run_beets_import(cfg: MusicSettings, args: list[str]) -> ImportResult:
    try:
        proc = subprocess.run(
            # -v: beets then logs each candidate and its distance, used in REASON.txt
            [sys.executable, "-m", "beets", "-v", *args],
            env=beets_env(cfg),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,  # one stream: keeps the verbose log and "Skipping." in order
            text=True,
            timeout=cfg.import_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return ImportResult(-1, f"{out}\nbeets import timed out after {cfg.import_timeout}s")
    return ImportResult(proc.returncode, proc.stdout)


def run_beet_cli(cfg: MusicSettings, args: list[str]) -> int:
    """Interactive passthrough (`media-ingest beet ...`) using the same beets config dir."""
    return subprocess.call([sys.executable, "-m", "beets", *args], env=beets_env(cfg))


def _unique_dest(parent: Path, name: str) -> Path:
    dest = parent / name
    if dest.exists():
        stem, suffix = (name, "") if not Path(name).suffix else (Path(name).stem, Path(name).suffix)
        dest = parent / f"{stem}-{int(time.time())}{suffix}"
    return dest


def send_to_review(cfg: MusicSettings, entry: Path, reason: str) -> None:
    print(f"[review] {entry.name}: {reason.splitlines()[0] if reason else ''}")
    if cfg.dry_run:
        return
    cfg.review.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest(cfg.review, entry.name)
    os.rename(entry, dest)
    reason_file = (dest / "REASON.txt") if dest.is_dir() else (cfg.review / f"{dest.name}.REASON.txt")
    reason_file.write_text(f"{reason}\n", encoding="utf-8")


def trash_leftovers(cfg: MusicSettings, entry: Path) -> None:
    """Move what beets left behind (cue/log/nfo/old REASON.txt, ...) to _trash/leftovers."""
    if not entry.exists():
        return
    dest_parent = cfg.trash / "leftovers"
    dest_parent.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest(dest_parent, entry.name)
    os.rename(entry, dest)
    os.utime(dest, None)  # 30-day purge counts from now


def summarize_output(text: str, lines: int = OUTPUT_TAIL_LINES) -> str:
    """The decision-relevant part of beets' output, without color codes."""
    all_lines = ANSI_RE.sub("", text).strip().splitlines()
    relevant = [line for line in all_lines if RELEVANT_LINE_RE.search(line)]
    return "\n".join((relevant or all_lines)[-lines:])


def process_entry(cfg: MusicSettings, entry: Path, importer: Importer) -> bool:
    """Import one inbox entry. Returns True if it ended up in review."""
    audio = find_audio_files(entry)
    if not audio:
        send_to_review(cfg, entry, "No audio files found.")
        return True
    # A loose audio file directly in _inbox is a single; folders are albums unless [singles].
    args = import_args(entry, singleton=entry.is_file())
    if cfg.dry_run:
        print(f"[dry-run] {entry.name}: beet {' '.join(args)}")
        return False
    if "-A" in args:
        fill_missing_tags_from_filenames(entry)

    result = importer(cfg, args)
    remaining = find_audio_files(entry) if entry.exists() else []
    if not remaining and result.returncode == 0:
        trash_leftovers(cfg, entry)
        print(f"[import] {entry.name}: imported {len(audio)} track(s)")
        return False

    if remaining:
        headline = (
            f"beets left {len(remaining)} of {len(audio)} track(s) unimported "
            "(weak match, duplicate, or error)."
        )
    else:
        headline = f"beets exited with status {result.returncode}."
    hint = (
        "Quiet mode only imports a candidate whose distance is below match.strong_rec_thresh "
        "in the beets config.yaml.\n"
        "Fix: add mbid-<musicbrainz-id> (release for albums, recording for singles) or [asis] "
        "to the folder or file name and move it back to _inbox, or import it interactively "
        "with `media-ingest beet import <path>` (add -s for a single)."
    )
    reason = f"{headline}\n{hint}\n\n--- beets output ---\n{summarize_output(result.output)}"
    if entry.exists():
        send_to_review(cfg, entry, reason)
    return True


def run_once(cfg: MusicSettings, tracker: SettleTracker, importer: Importer = run_beets_import) -> None:
    if not cfg.inbox.exists():
        return
    entries = [
        e for e in sorted(cfg.inbox.iterdir())
        if not e.name.startswith(".") and tracker.is_entry_settled(e)
    ]
    review_count = 0
    with Progress(cfg, "music-sorter", len(entries), enabled=not cfg.dry_run) as progress:
        for entry in entries:
            try:
                outcome = "review" if process_entry(cfg, entry, importer) else "imported"
            except OSError as exc:  # anything else is logged by run_polling_loop
                print(f"[error] {entry.name}: {exc}")
                outcome = "error"
                if entry.exists():
                    send_to_review(cfg, entry, f"media-ingest error: {exc}")
                    outcome = "review"
            review_count += outcome == "review"
            progress.advance(outcome)

    tracker.prune_missing()
    if review_count > 0 and not cfg.dry_run:
        send_alert(
            f"{review_count} item(s) moved to music/_review.",
            title="music-sorter",
            cfg=cfg,
        )


def run_service(cfg: MusicSettings, once: bool = False) -> None:
    tracker = SettleTracker(cfg.settle)
    run_polling_loop("music-sorter", cfg.interval, lambda: run_once(cfg, tracker), once=once)
