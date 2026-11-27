import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from media_ingest.config import MovieSettings, PhotoSettings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith("MEDIA_INGEST_") or key == "TZ":
            monkeypatch.delenv(key)


def test_photo_prefix_and_defaults(monkeypatch):
    monkeypatch.setenv("MEDIA_INGEST_PHOTOS_INBOX", "/x/in")
    monkeypatch.setenv("MEDIA_INGEST_PHOTOS_MODE", "PLAN")
    monkeypatch.setenv("MEDIA_INGEST_MOVIES_INBOX", "/movies/elsewhere")
    cfg = PhotoSettings()
    assert cfg.inbox == Path("/x/in")
    assert cfg.mode == "plan"
    assert cfg.settle == 300
    assert cfg.tz.key == "Europe/Berlin"


def test_unprefixed_names_are_ignored(monkeypatch):
    monkeypatch.setenv("INBOX", "/legacy")
    assert PhotoSettings().inbox == Path("/photos/_inbox")


def test_shared_telegram_and_tz(monkeypatch):
    monkeypatch.setenv("MEDIA_INGEST_TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("MEDIA_INGEST_TELEGRAM_CHAT_ID", "-1001234")
    monkeypatch.setenv("TZ", "UTC")
    monkeypatch.setenv("MEDIA_INGEST_MOVIES_RADARR_API_KEY", "k")
    for cfg in (PhotoSettings(), MovieSettings()):
        assert cfg.telegram_bot_token.get_secret_value() == "123:abc"
        assert cfg.telegram_chat_id == "-1001234"
        assert cfg.tz.key == "UTC"


def test_movie_settings_parsing(monkeypatch):
    monkeypatch.setenv("MEDIA_INGEST_MOVIES_RADARR_API_KEY", "secret")
    monkeypatch.setenv("MEDIA_INGEST_MOVIES_RADARR_URL", "http://radarr:7878/")
    monkeypatch.setenv("MEDIA_INGEST_MOVIES_DRY_RUN", "1")
    cfg = MovieSettings()
    assert cfg.radarr_api_key.get_secret_value() == "secret"
    assert cfg.radarr_url == "http://radarr:7878"
    assert cfg.dry_run is True
    assert cfg.settle == 600


def test_dotenv_file_is_ignored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("MEDIA_INGEST_PHOTOS_INBOX=/from/dotenv\n")
    assert PhotoSettings().inbox == Path("/photos/_inbox")


def test_missing_or_empty_api_key_fails(monkeypatch):
    with pytest.raises(ValidationError):
        MovieSettings()
    monkeypatch.setenv("MEDIA_INGEST_MOVIES_RADARR_API_KEY", "")
    with pytest.raises(ValidationError):
        MovieSettings()
