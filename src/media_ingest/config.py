"""Central configuration: the only place environment variables are read.

Settings come from the process environment only; no `.env` file is read. In
deployment, compose provides the variables (`environment:` and `env_file:` in
deploy/compose.yaml). Names are case-insensitive; empty values count as unset.

Variable names are namespaced so all services can share one environment:

- `MEDIA_INGEST_PHOTOS_<FIELD>`  photo sorter, e.g. `MEDIA_INGEST_PHOTOS_INBOX`
- `MEDIA_INGEST_MOVIES_<FIELD>`  Radarr importer, e.g. `MEDIA_INGEST_MOVIES_RADARR_API_KEY`
- `MEDIA_INGEST_MUSIC_<FIELD>`   beets importer, e.g. `MEDIA_INGEST_MUSIC_BEETS_DIR`
- `MEDIA_INGEST_TELEGRAM_BOT_TOKEN`, `MEDIA_INGEST_TELEGRAM_CHAT_ID`  shared by all
- `TZ`                           the standard variable, deliberately unprefixed

Directories a service writes to are annotated as `ManagedDir`; `ensure_dirs()` creates them
and checks they are writable. It is called explicitly at startup and before each run, never
during validation, so building settings has no side effects.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_PREFIX = "MEDIA_INGEST_"


class EnsureDir:
    """Field marker: the directory is created by ensure_dirs() and must be writable."""


# A directory the service writes to (inbox, review, trash, ...).
ManagedDir = Annotated[Path, EnsureDir()]


class DirectoryError(RuntimeError):
    """One or more managed directories can't be created or aren't writable."""


def is_singles_folder_name(name: str) -> bool:
    """`singles`, `single`, or anything containing `[singles]`, optionally with `[asis]`.

    Shared by the music sorter (which folders are permanent singles drop folders) and the
    validation of MEDIA_INGEST_MUSIC_INBOX_FOLDERS.
    """
    lowered = name.lower()
    return "[singles]" in lowered or lowered.replace("[asis]", "").strip() in {"singles", "single"}


class CommonSettings(BaseSettings):
    """Settings shared by every service. Explicit aliases bypass the per-service prefix."""

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_ignore_empty=True,
        extra="ignore",
        frozen=True,
        populate_by_name=True,
    )

    tz: ZoneInfo = Field(default=ZoneInfo("Europe/Berlin"), validation_alias="TZ")
    # Telegram alerts: both must be set, otherwise alerts are off.
    telegram_bot_token: SecretStr = Field(
        default=SecretStr(""), validation_alias=f"{ENV_PREFIX}TELEGRAM_BOT_TOKEN"
    )
    telegram_chat_id: str = Field(default="", validation_alias=f"{ENV_PREFIX}TELEGRAM_CHAT_ID")
    # One message per run with a progress bar, edited while items are processed.
    telegram_progress: bool = Field(default=True, validation_alias=f"{ENV_PREFIX}TELEGRAM_PROGRESS")

    def managed_dirs(self) -> list[Path]:
        """All fields annotated as ManagedDir, plus extra_dirs()."""
        fields = type(self).model_fields
        marked = [n for n, f in fields.items() if any(isinstance(m, EnsureDir) for m in f.metadata)]
        return [getattr(self, name) for name in marked] + self.extra_dirs()

    def extra_dirs(self) -> list[Path]:
        """Further directories to manage that aren't fields themselves."""
        return []

    def ensure_dirs(self) -> None:
        """Create all managed directories and check they are writable.

        Raises DirectoryError listing every problem, so a missing permission shows up at
        startup with the paths and the uid/gid instead of halfway through an import.
        """
        problems = []
        for directory in self.managed_dirs():
            try:
                directory.mkdir(parents=True, exist_ok=True)
                # A real write: os.access() can be wrong with ACLs and on network shares.
                with tempfile.TemporaryFile(dir=directory, prefix=".media-ingest-write-test-"):
                    pass
            except OSError as exc:
                problems.append(f"  {directory}: {exc.strerror or exc}")
        if problems:
            raise DirectoryError(
                f"directories missing or not writable for uid {os.getuid()} / gid {os.getgid()}:\n"
                + "\n".join(problems)
            )


class PhotoSettings(CommonSettings):
    model_config = SettingsConfigDict(env_prefix=f"{ENV_PREFIX}PHOTOS_")

    inbox: ManagedDir = Path("/photos/_inbox")
    library: ManagedDir = Path("/photos/library")
    review: ManagedDir = Path("/photos/_review")
    trash: ManagedDir = Path("/photos/_trash")
    logs: ManagedDir = Path("/logs")
    processed_tree: str = "PROCESSED"
    mode: str = "move"
    interval: int = 300
    settle: int = 300
    allow_mtime_fallback: bool = False

    @field_validator("mode")
    @classmethod
    def _lower_mode(cls, v: str) -> str:
        return v.lower()


class MovieSettings(CommonSettings):
    model_config = SettingsConfigDict(env_prefix=f"{ENV_PREFIX}MOVIES_")

    radarr_url: str = "http://radarr:7878"
    radarr_api_key: SecretStr
    inbox: ManagedDir = Path("/movies/_inbox")
    review: ManagedDir = Path("/movies/_review")
    root: str = "/movies/library"
    quality_profile_id: int = 1
    interval: int = 300
    settle: int = 600
    dry_run: bool = False

    @field_validator("radarr_url")
    @classmethod
    def _strip_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/")


class MusicSettings(CommonSettings):
    """Library path, matching rules and plugins live in `<beets_dir>/config.yaml` (beets' own)."""

    model_config = SettingsConfigDict(env_prefix=f"{ENV_PREFIX}MUSIC_")

    inbox: ManagedDir = Path("/music/_inbox")
    review: ManagedDir = Path("/music/_review")
    trash: ManagedDir = Path("/music/_trash")
    beets_dir: ManagedDir = Path("/config")
    # Permanent drop folders created inside the inbox (JSON list via env, [] for none).
    inbox_folders: list[str] = ["singles", "singles [asis]"]
    interval: int = 300
    settle: int = 300
    import_timeout: int = 1800
    dry_run: bool = False

    @field_validator("inbox_folders")
    @classmethod
    def _only_singles_folders(cls, names: list[str]) -> list[str]:
        # Any other name would be imported as an album, trashed, and re-created every run.
        bad = [n for n in names if not is_singles_folder_name(n)]
        if bad:
            raise ValueError(
                f"not a singles folder name: {bad}; use singles, single, or '... [singles]', "
                "optionally with [asis]"
            )
        return names

    def extra_dirs(self) -> list[Path]:
        return [self.trash / "leftovers", *(self.inbox / name for name in self.inbox_folders)]
