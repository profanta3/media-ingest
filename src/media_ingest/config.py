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
"""

from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_PREFIX = "MEDIA_INGEST_"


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


class PhotoSettings(CommonSettings):
    model_config = SettingsConfigDict(env_prefix=f"{ENV_PREFIX}PHOTOS_")

    inbox: Path = Path("/photos/_inbox")
    library: Path = Path("/photos/library")
    review: Path = Path("/photos/_review")
    trash: Path = Path("/photos/_trash")
    logs: Path = Path("/logs")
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
    inbox: Path = Path("/movies/_inbox")
    review: Path = Path("/movies/_review")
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

    inbox: Path = Path("/music/_inbox")
    review: Path = Path("/music/_review")
    trash: Path = Path("/music/_trash")
    beets_dir: Path = Path("/config")
    interval: int = 300
    settle: int = 300
    import_timeout: int = 1800
    dry_run: bool = False
