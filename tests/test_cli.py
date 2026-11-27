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
