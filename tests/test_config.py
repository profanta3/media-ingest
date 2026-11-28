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


def test_managed_dirs_come_from_annotations(tmp_path):
    from media_ingest.config import MusicSettings, PhotoSettings

    photos = PhotoSettings(inbox=tmp_path / "in", library=tmp_path / "lib", review=tmp_path / "rev",
                           trash=tmp_path / "trash", logs=tmp_path / "logs")
    assert sorted(photos.managed_dirs()) == sorted(
        tmp_path / n for n in ("in", "lib", "rev", "trash", "logs")
    )
    music = MusicSettings(inbox=tmp_path / "in", review=tmp_path / "rev", trash=tmp_path / "t",
                          beets_dir=tmp_path / "beets")
    assert tmp_path / "t" / "leftovers" in music.managed_dirs()
    assert tmp_path / "in" / "singles [asis]" in music.managed_dirs()


def test_ensure_dirs_creates_everything(tmp_path):
    from media_ingest.config import MusicSettings

    cfg = MusicSettings(inbox=tmp_path / "music/_inbox", review=tmp_path / "music/_review",
                        trash=tmp_path / "music/_trash", beets_dir=tmp_path / "beets")
    cfg.ensure_dirs()
    for d in ("music/_inbox/singles", "music/_inbox/singles [asis]", "music/_review",
              "music/_trash/leftovers", "beets"):
        assert (tmp_path / d).is_dir(), d
    assert not list((tmp_path / "beets").iterdir())  # the write test leaves nothing behind


def test_inbox_folders_from_env(monkeypatch, tmp_path):
    from media_ingest.config import MusicSettings

    monkeypatch.setenv("MEDIA_INGEST_MUSIC_INBOX_FOLDERS", '["singles", "youtube [singles] [asis]"]')
    assert MusicSettings().inbox_folders == ["singles", "youtube [singles] [asis]"]
    monkeypatch.setenv("MEDIA_INGEST_MUSIC_INBOX_FOLDERS", "[]")
    assert MusicSettings().inbox_folders == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_ensure_dirs_reports_unwritable_dirs(tmp_path):
    from media_ingest.config import DirectoryError, MusicSettings

    locked = tmp_path / "music"
    (locked / "_trash").mkdir(parents=True)
    (locked / "_trash").chmod(0o555)  # exists, but not writable (like the TrueNAS case)
    cfg = MusicSettings(inbox=locked / "_inbox", review=locked / "_review",
                        trash=locked / "_trash", beets_dir=tmp_path / "beets")
    try:
        with pytest.raises(DirectoryError) as exc:
            cfg.ensure_dirs()
    finally:
        (locked / "_trash").chmod(0o755)
    message = str(exc.value)
    assert f"uid {os.getuid()}" in message
    assert str(locked / "_trash") in message and "leftovers" in message
    assert str(locked / "_inbox") not in message  # only the broken paths are listed


def test_inbox_folders_must_be_singles_folders(monkeypatch):
    from media_ingest.config import MusicSettings

    monkeypatch.setenv("MEDIA_INGEST_MUSIC_INBOX_FOLDERS", '["singles", "youtube [asis]"]')
    with pytest.raises(ValidationError, match="youtube"):
        MusicSettings()
    monkeypatch.setenv("MEDIA_INGEST_MUSIC_INBOX_FOLDERS", '["single", "YouTube [singles] [asis]"]')
    assert MusicSettings().inbox_folders == ["single", "YouTube [singles] [asis]"]
