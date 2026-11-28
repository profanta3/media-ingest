"""CLI entrypoint for media-ingest."""

from __future__ import annotations

import argparse
import importlib.util
import sys

from media_ingest import movies, music, photos
from media_ingest.config import (
    CommonSettings,
    DirectoryError,
    MovieSettings,
    MusicSettings,
    PhotoSettings,
)


def _require_beets() -> None:
    if importlib.util.find_spec("beets") is None:
        sys.exit("beets is not installed; install media-ingest with the 'music' extra.")


def _prepared(cfg: CommonSettings) -> CommonSettings:
    """Create/check the service's directories; exit with a clear message if that fails."""
    try:
        cfg.ensure_dirs()
    except DirectoryError as exc:
        sys.exit(f"[fatal] {exc}\nFix the ownership/ACLs of these paths (see deploy/README.md).")
    return cfg


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    # `beet` hands everything after it to beets unchanged; argparse's REMAINDER would reject
    # arguments starting with "-" (e.g. `media-ingest beet -v import ...`).
    if argv[:1] == ["beet"]:
        _require_beets()
        sys.exit(music.run_beet_cli(MusicSettings(), argv[1:]))

    parser = argparse.ArgumentParser(
        prog="media-ingest",
        description="Inbox sorters for photos (exiftool), movies (Radarr), and music (beets).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for name, help_text in [
        ("photos", "Run the photo/video inbox sorter."),
        ("movies", "Run the Radarr movie inbox importer."),
        ("music", "Run the beets music inbox importer."),
    ]:
        p = sub.add_parser(name, help=help_text)
        p.add_argument(
            "--once",
            action="store_true",
            help="Run a single scan pass and exit (useful for big batches or testing).",
        )

    # Only listed for --help; handled before parsing (see above).
    sub.add_parser(
        "beet",
        help="Run any beets command with the music sorter's beets config "
        "(e.g. `media-ingest beet import /music/_review/<album>`).",
        add_help=False,
    )

    args = parser.parse_args(argv)
    if args.command == "photos":
        photos.run_service(_prepared(PhotoSettings()), once=args.once)
    elif args.command == "movies":
        movies.run_service(_prepared(MovieSettings()), once=args.once)
    elif args.command == "music":
        _require_beets()
        music.run_service(_prepared(MusicSettings()), once=args.once)


if __name__ == "__main__":
    main()
