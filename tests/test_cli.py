import pytest

from media_ingest import cli, music


def test_beet_passes_dashed_arguments_through(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_require_beets", lambda: None)
    monkeypatch.setattr(music, "run_beet_cli", lambda cfg, args: calls.append(args) or 3)

    with pytest.raises(SystemExit) as exc:
        cli.main(["beet", "-v", "import", "-q", "/music/_review/Album"])

    assert calls == [["-v", "import", "-q", "/music/_review/Album"]]
    assert exc.value.code == 3


def test_service_exits_clearly_when_dirs_are_not_writable(monkeypatch):
    from media_ingest import photos
    from media_ingest.config import DirectoryError, PhotoSettings

    def broken(self):
        raise DirectoryError("directories missing or not writable for uid 568 / gid 568:\n  /photos/_trash: Permission denied")

    monkeypatch.setattr(PhotoSettings, "ensure_dirs", broken)
    monkeypatch.setattr(photos, "run_service", lambda *a, **k: pytest.fail("must not start"))
    with pytest.raises(SystemExit) as exc:
        cli.main(["photos", "--once"])
    assert "/photos/_trash: Permission denied" in str(exc.value.code)
