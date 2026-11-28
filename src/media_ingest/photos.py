"""Photo and video inbox sorter backed by exiftool."""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from media_ingest.common import (
    Progress,
    SettleTracker,
    remove_empty_dirs,
    run_polling_loop,
    send_alert,
    sha256_file,
)
from media_ingest.config import PhotoSettings
from media_ingest.dates import EXIFTOOL_TAGS, pick_date

RAW_EXTS = {
    "cr2", "cr3", "crw", "nef", "nrw", "arw", "srf", "sr2",
    "raf", "orf", "rw2", "dng", "pef", "srw", "x3f", "iiq", "3fr",
}
PROCESSED_EXTS = {
    "jpg", "jpeg", "png", "heic", "heif", "tif", "tiff", "webp", "avif", "gif",
}
VIDEO_EXTS = {"mp4", "mov", "m4v", "avi", "mts", "m2ts", "3gp"}
SIDECAR_EXTS = {"xmp", "pp3", "dop"}
SKIP_NAMES = {"Thumbs.db", ".DS_Store"}


def group_sidecars(all_files: list[Path]) -> tuple[list[Path], dict[Path, list[Path]]]:
    """Pair sidecar files (.xmp/.pp3/.dop) with their primary image (both naming styles)."""
    primaries: list[Path] = []
    sidecars: list[Path] = []
    for p in all_files:
        if p.suffix.lstrip(".").lower() in SIDECAR_EXTS:
            sidecars.append(p)
        else:
            primaries.append(p)

    sidecar_map: dict[Path, list[Path]] = {p: [] for p in primaries}
    by_exact_name = {p: p for p in primaries}
    by_dir_stem: dict[tuple[Path, str], list[Path]] = {}
    for p in primaries:
        by_dir_stem.setdefault((p.parent, p.stem.lower()), []).append(p)

    orphan_sidecars: list[Path] = []
    for sc in sidecars:
        # Style 1: IMG_1.CR3.xmp -> IMG_1.CR3
        candidate = sc.with_suffix("")
        if candidate in by_exact_name:
            sidecar_map[candidate].append(sc)
            continue
        # Style 2: IMG_1.xmp -> match stem in same folder, preferring RAW
        matches = by_dir_stem.get((sc.parent, sc.stem.lower()), [])
        if matches:
            matches.sort(key=lambda x: x.suffix.lstrip(".").lower() not in RAW_EXTS)
            sidecar_map[matches[0]].append(sc)
        else:
            orphan_sidecars.append(sc)

    for osc in orphan_sidecars:
        primaries.append(osc)
        sidecar_map[osc] = []

    return primaries, sidecar_map


def sidecar_target_name(primary_target: Path, original_primary: Path, sidecar: Path) -> Path:
    if sidecar.name.lower().startswith(original_primary.name.lower() + "."):
        suffix = sidecar.name[len(original_primary.name) :]
        return primary_target.with_name(primary_target.name + suffix)
    return primary_target.with_suffix(sidecar.suffix.lower())


def collect_settled_files(
    inbox: Path, tracker: SettleTracker
) -> tuple[list[Path], dict[Path, list[Path]]]:
    if not inbox.exists():
        return [], {}
    now = time.time()
    all_files: list[Path] = []

    for root, dirs, files in os.walk(inbox):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "@eaDir"]
        for name in files:
            if name.startswith(".") or name in SKIP_NAMES or name.endswith((".part", ".tmp")):
                continue
            p = Path(root) / name
            if tracker.is_file_settled(p, now=now):
                all_files.append(p)

    tracker.prune_missing()
    return group_sidecars(all_files)


def read_exif_batch(paths: list[Path]) -> dict[Path, dict]:
    results: dict[Path, dict] = {}
    # -G0: keys come back as e.g. "EXIF:DateTimeOriginal", matching EXIFTOOL_TAGS (see dates.py)
    tags = [f"-{tag}" for tag in EXIFTOOL_TAGS]
    for i in range(0, len(paths), 500):
        chunk = paths[i : i + 500]
        cmd = ["exiftool", "-j", "-G0", "-api", "QuickTimeUTC", *tags, *[str(p) for p in chunk]]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if not proc.stdout.strip():
            continue
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            continue
        for entry in data:
            results[Path(entry.get("SourceFile", ""))] = entry
    return results


def write_date_back(
    path: Path, sidecars: list[Path], captured: dt.datetime, is_raw: bool
) -> list[Path]:
    """Write recovered date back, preserving mtime (-P) and existing XMP edits."""
    exif_str = captured.strftime("%Y:%m:%d %H:%M:%S")
    if is_raw:
        existing_xmp = next((s for s in sidecars if s.suffix.lower() == ".xmp"), None)
        target_xmp = existing_xmp or path.with_name(f"{path.name}.xmp")
        cmd = [
            "exiftool", "-P", "-overwrite_original",
            f"-XMP:DateCreated={exif_str}",
            f"-EXIF:DateTimeOriginal={exif_str}",
            str(target_xmp),
        ]
        subprocess.run(cmd, capture_output=True, check=False)
        if target_xmp.exists() and target_xmp not in sidecars:
            sidecars.append(target_xmp)
    else:
        cmd = ["exiftool", "-P", "-overwrite_original", f"-DateTimeOriginal={exif_str}", str(path)]
        subprocess.run(cmd, capture_output=True, check=False)
    return sidecars


def move_to_review(cfg: PhotoSettings, path: Path, sidecars: list[Path], bucket: str) -> Path:
    dest = cfg.review / bucket / path.relative_to(cfg.inbox)
    if cfg.mode == "move":
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.rename(path, dest)
        for sc in sidecars:
            os.rename(sc, dest.parent / sc.name)
    return dest


def move_to_trash(cfg: PhotoSettings, path: Path, sidecars: list[Path]) -> Path:
    dest = cfg.trash / "duplicates" / path.name
    if cfg.mode == "move":
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest = dest.with_name(f"{dest.stem}-{int(time.time())}{dest.suffix}")
        os.rename(path, dest)
        os.utime(dest, None)
        for sc in sidecars:
            sc_dest = dest.parent / sc.name
            os.rename(sc, sc_dest)
            os.utime(sc_dest, None)
    return dest


def _sort_one(
    cfg: PhotoSettings, src: Path, sidecars: list[Path], meta: dict, writer: Any
) -> str:
    """Sort one file (plus sidecars), log its CSV row, and return the outcome for progress."""
    ext = src.suffix.lstrip(".").lower()

    if ext in RAW_EXTS:
        tree, is_raw = "RAW", True
    elif ext in PROCESSED_EXTS:
        tree, is_raw = cfg.processed_tree, False
    elif ext in VIDEO_EXTS:
        tree, is_raw = "VIDEO", False
    else:
        target = move_to_review(cfg, src, sidecars, "unknown-type")
        writer.writerow(
            [dt.datetime.now(cfg.tz).isoformat(), cfg.mode, str(src), str(target), "n/a", "review:unknown-type"]
        )
        return "review"

    captured, date_source = pick_date(
        src,
        inbox=cfg.inbox,
        meta=meta,
        tz=cfg.tz,
        allow_mtime_fallback=cfg.allow_mtime_fallback,
    )
    if not captured:
        target = move_to_review(cfg, src, sidecars, "no-date")
        writer.writerow(
            [dt.datetime.now(cfg.tz).isoformat(), cfg.mode, str(src), str(target), "missing", "review:no-date"]
        )
        return "review"

    if cfg.mode == "move" and date_source in {"filename", "folder-override"} and tree != "VIDEO":
        sidecars = write_date_back(src, sidecars, captured, is_raw)

    full_hash = sha256_file(src)
    date_dir = cfg.library / tree / captured.strftime("%Y/%m/%d")
    stem_base = captured.strftime("%Y-%m-%d-%H%M%S")
    target = date_dir / f"{stem_base}-{full_hash[:8]}.{ext}"

    action = "move"
    if target.exists():
        if sha256_file(target) == full_hash:
            trash_dest = move_to_trash(cfg, src, sidecars)
            writer.writerow(
                [dt.datetime.now(cfg.tz).isoformat(), cfg.mode, str(src), str(trash_dest), date_source, "duplicate"]
            )
            return "duplicate"
        target = date_dir / f"{stem_base}-{full_hash[:12]}.{ext}"

    if cfg.mode == "move":
        target.parent.mkdir(parents=True, exist_ok=True)
        os.rename(src, target)
        for sc in sidecars:
            os.rename(sc, sidecar_target_name(target, src, sc))
    else:
        action = "plan"

    writer.writerow(
        [dt.datetime.now(cfg.tz).isoformat(), cfg.mode, str(src), str(target), date_source, action]
    )
    return "sorted" if action == "move" else "planned"


def run_once(cfg: PhotoSettings, tracker: SettleTracker) -> None:
    primaries, sidecar_map = collect_settled_files(cfg.inbox, tracker)
    if not primaries:
        return

    meta_map = read_exif_batch(primaries)
    cfg.logs.mkdir(parents=True, exist_ok=True)
    log_file = cfg.logs / f"{dt.datetime.now(cfg.tz).strftime('%Y-%m')}.csv"
    write_header = not log_file.exists()

    review_count = 0

    with log_file.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        if write_header:
            writer.writerow(["timestamp", "mode", "source", "target", "date_source", "action"])

        with Progress(cfg, "photo-sorter", len(primaries), enabled=cfg.mode == "move") as progress:
            for src in primaries:
                outcome = _sort_one(cfg, src, sidecar_map.get(src, []), meta_map.get(src, {}), writer)
                review_count += outcome == "review"
                progress.advance(outcome)

    if cfg.mode == "move":
        remove_empty_dirs(cfg.inbox)
        if review_count > 0:
            send_alert(
                f"{review_count} item(s) moved to photos/_review.",
                title="photo-sorter",
                cfg=cfg,
            )


def run_service(cfg: PhotoSettings, once: bool = False) -> None:
    tracker = SettleTracker(cfg.settle)
    run_polling_loop(
        "photo-sorter",
        cfg.interval,
        lambda: run_once(cfg, tracker),
        once=once,
        prepare=cfg.ensure_dirs,
    )
