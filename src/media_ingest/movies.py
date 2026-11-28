"""Watch-folder importer for Radarr (/api/v3)."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

from media_ingest.common import Progress, SettleTracker, run_polling_loop, send_alert
from media_ingest.config import MovieSettings

VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".ts", ".wmv"}
SAMPLE_MAX_BYTES = 300 * 1024 * 1024
TMDB_RE = re.compile(r"(?:tmdbid[-=]|tmdb-)(\d+)", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def normalize_title(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def extract_tmdb_id(entry_name: str, video_name: str = "") -> int | None:
    m = TMDB_RE.search(entry_name) or TMDB_RE.search(video_name)
    return int(m.group(1)) if m else None


def find_main_videos(entry: Path) -> list[Path]:
    candidates = [entry] if entry.is_file() else [p for p in entry.rglob("*") if p.is_file()]
    videos: list[Path] = []
    for p in candidates:
        if p.suffix.lower() not in VIDEO_EXTS:
            continue
        if "sample" in p.name.lower() and p.stat().st_size < SAMPLE_MAX_BYTES:
            continue
        videos.append(p)
    return videos


def match_exact_candidate(results: list[dict], title: str, year: int) -> list[dict]:
    norm_target = normalize_title(title)
    exact: list[dict] = []
    for cand in results:
        if cand.get("year") != year:
            continue
        titles = [cand.get("title", ""), cand.get("originalTitle", "")]
        titles.extend(alt.get("title", "") for alt in cand.get("alternateTitles", []))
        if any(normalize_title(t) == norm_target for t in titles if t):
            exact.append(cand)
    return exact


class RadarrClient:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def request(self, method: str, path: str, payload: dict | None = None) -> dict | list:
        url = f"{self.base_url}/api/v3{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"X-Api-Key": self.api_key}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}

    def wait_for_command(self, cmd_id: int, timeout: int = 600) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = self.request("GET", f"/command/{cmd_id}")
            if isinstance(status, dict) and status.get("status") in {"completed", "failed", "aborted"}:
                return status
            time.sleep(5)
        return {"status": "timeout"}


def resolve_movie(client: RadarrClient, entry_name: str, video_name: str) -> tuple[dict | None, str]:
    tmdb_id = extract_tmdb_id(entry_name, video_name)
    if tmdb_id is not None:
        movie = client.request("GET", f"/movie/lookup/tmdb?tmdbId={tmdb_id}")
        return (movie if isinstance(movie, dict) else None), "tmdb-override"

    parsed = client.request("GET", f"/parse?title={urllib.parse.quote(entry_name)}")
    if isinstance(parsed, dict) and parsed.get("movie"):
        return parsed["movie"], "existing"

    info = parsed.get("parsedMovieInfo", {}) if isinstance(parsed, dict) else {}
    title = info.get("primaryMovieTitle") or info.get("movieTitle")
    year = info.get("year")
    if not year:
        ym = YEAR_RE.search(entry_name)
        year = int(ym.group(1)) if ym else None
    if not title or not year:
        return None, "Missing title or release year; add tmdbid-<id> to folder name."

    term = urllib.parse.quote(f"{title} {year}")
    results = client.request("GET", f"/movie/lookup?term={term}")
    exact = match_exact_candidate(results if isinstance(results, list) else [], title, int(year))

    if len(exact) == 1:
        return exact[0], "lookup-exact"
    if len(exact) == 0:
        return None, f"No exact TMDB match for '{title} ({year})'."
    return None, f"Ambiguous match ({len(exact)} candidates) for '{title} ({year})'; add tmdbid-<id>."


def ensure_movie_in_radarr(client: RadarrClient, cfg: MovieSettings, movie: dict) -> int:
    if movie.get("id"):
        return int(movie["id"])
    existing = client.request("GET", f"/movie?tmdbId={movie['tmdbId']}")
    if isinstance(existing, list) and existing:
        return int(existing[0]["id"])

    payload = {
        "tmdbId": movie["tmdbId"],
        "title": movie["title"],
        "year": movie["year"],
        "qualityProfileId": cfg.quality_profile_id,
        "rootFolderPath": cfg.root,
        "monitored": False,
        "addOptions": {"searchForMovie": False},
    }
    created = client.request("POST", "/movie", payload)
    assert isinstance(created, dict)
    return int(created["id"])


def import_entry(client: RadarrClient, entry: Path, video: Path, movie_id: int) -> tuple[bool, str]:
    folder_param = urllib.parse.quote(str(entry if entry.is_dir() else entry.parent))
    items = client.request("GET", f"/manualimport?folder={folder_param}&filterExistingFiles=true")
    if not isinstance(items, list):
        return False, "Unexpected response from Radarr ManualImport."

    target_item = next((it for it in items if Path(it.get("path", "")) == video), None)
    if not target_item:
        return False, "Radarr ManualImport did not detect the video file."

    payload = {
        "name": "ManualImport",
        "importMode": "Move",
        "files": [
            {
                "path": target_item["path"],
                "folderName": entry.name,
                "movieId": movie_id,
                "quality": target_item["quality"],
                "languages": target_item.get("languages", []),
                "releaseGroup": target_item.get("releaseGroup", ""),
            }
        ],
    }
    cmd = client.request("POST", "/command", payload)
    assert isinstance(cmd, dict)
    result = client.wait_for_command(int(cmd["id"]))
    if result.get("status") != "completed":
        return False, f"Radarr ManualImport command ended with status: {result.get('status')}"

    if video.exists():
        return False, "ManualImport completed, but the video file is still in _inbox."

    if entry.is_dir() and entry.exists():
        shutil.rmtree(entry, ignore_errors=True)
    return True, "imported"


def send_to_review(cfg: MovieSettings, entry: Path, reason: str) -> None:
    print(f"[review] {entry.name}: {reason}")
    if cfg.dry_run:
        return
    cfg.review.mkdir(parents=True, exist_ok=True)
    dest = cfg.review / entry.name
    if dest.exists():
        dest = cfg.review / f"{entry.stem}-{int(time.time())}{entry.suffix}"
    os.rename(entry, dest)
    reason_file = (dest / "REASON.txt") if dest.is_dir() else (cfg.review / f"{dest.name}.REASON.txt")
    reason_file.write_text(f"{reason}\n", encoding="utf-8")


def process_entry(cfg: MovieSettings, client: RadarrClient, entry: Path) -> str:
    """Import one inbox entry; returns the outcome ("imported", "review", or "matched")."""
    videos = find_main_videos(entry)
    if len(videos) == 0:
        send_to_review(cfg, entry, "No video file found.")
        return "review"
    if len(videos) > 1:
        send_to_review(cfg, entry, f"Multiple video files ({len(videos)}) found in one folder.")
        return "review"

    video = videos[0]
    movie, info = resolve_movie(client, entry.name, video.name)
    if not movie:
        send_to_review(cfg, entry, info)
        return "review"

    print(f"[match] {entry.name} -> {movie.get('title')} ({movie.get('year')}) [{info}]")
    if cfg.dry_run:
        return "matched"

    try:
        movie_id = ensure_movie_in_radarr(client, cfg, movie)
        ok, reason = import_entry(client, entry, video, movie_id)
        if not ok:
            send_to_review(cfg, entry, reason)
            return "review"
    # Any failure (HTTP, unexpected JSON shape, ...) sends the entry to review; otherwise the
    # same entry would fail again on every polling run.
    except Exception as exc:  # noqa: BLE001
        send_to_review(cfg, entry, f"Radarr API error: {exc}")
        return "review"
    return "imported"


def run_once(cfg: MovieSettings, client: RadarrClient, tracker: SettleTracker) -> None:
    if not cfg.inbox.exists():
        return
    entries = [
        e for e in sorted(cfg.inbox.iterdir())
        if not e.name.startswith(".") and tracker.is_entry_settled(e)
    ]
    review_count = 0
    with Progress(cfg, "radarr-inbox", len(entries), enabled=not cfg.dry_run) as progress:
        for entry in entries:
            outcome = process_entry(cfg, client, entry)
            review_count += outcome == "review"
            progress.advance(outcome)

    tracker.prune_missing()
    if review_count > 0:
        send_alert(
            f"{review_count} item(s) moved to movies/_review.",
            title="radarr-inbox",
            cfg=cfg,
        )


def run_service(cfg: MovieSettings, once: bool = False) -> None:
    client = RadarrClient(cfg.radarr_url, cfg.radarr_api_key.get_secret_value())
    tracker = SettleTracker(cfg.settle)
    run_polling_loop(
        "radarr-inbox",
        cfg.interval,
        lambda: run_once(cfg, client, tracker),
        once=once,
        prepare=cfg.ensure_dirs,
    )
