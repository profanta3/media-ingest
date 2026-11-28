import urllib.error
import urllib.parse

import pytest

from media_ingest import common
from media_ingest.config import CommonSettings


class FakeResponse:
    def __init__(self, body: bytes = b'{"ok": true, "result": {"message_id": 1}}'):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def fake_urlopen(req, timeout):
        calls.append(req)
        return FakeResponse()

    monkeypatch.setattr(common.urllib.request, "urlopen", fake_urlopen)
    return calls


def settings(**kwargs) -> CommonSettings:
    return CommonSettings(**kwargs)


def test_sends_plain_text_message(sent):
    cfg = settings(telegram_bot_token="123:abc", telegram_chat_id="-1001234")
    common.send_alert("2 item(s) moved to music/_review.", title="music-sorter", cfg=cfg)

    (req,) = sent
    assert req.full_url == "https://api.telegram.org/bot123:abc/sendMessage"
    assert req.get_method() == "POST"
    body = urllib.parse.parse_qs(req.data.decode())
    assert body == {"chat_id": ["-1001234"], "text": ["music-sorter: 2 item(s) moved to music/_review."]}


@pytest.mark.parametrize(
    "kwargs", [{}, {"telegram_bot_token": "123:abc"}, {"telegram_chat_id": "-1001234"}]
)
def test_disabled_unless_token_and_chat_id_are_set(sent, monkeypatch, kwargs):
    monkeypatch.delenv("MEDIA_INGEST_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("MEDIA_INGEST_TELEGRAM_CHAT_ID", raising=False)
    common.send_alert("x", title="t", cfg=settings(**kwargs))
    assert sent == []


def test_failure_is_logged_without_token(monkeypatch, capsys):
    def failing_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(common.urllib.request, "urlopen", failing_urlopen)
    cfg = settings(telegram_bot_token="123:secret", telegram_chat_id="1")
    common.send_alert("x", title="t", cfg=cfg)

    out = capsys.readouterr().out
    assert "HTTP 401" in out
    assert "secret" not in out


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def calls_of(sent):
    out = []
    for req in sent:
        method = req.full_url.rsplit("/", 1)[1]
        out.append((method, dict(urllib.parse.parse_qsl(req.data.decode()))))
    return out


def progress_cfg(**kwargs) -> CommonSettings:
    return settings(telegram_bot_token="123:abc", telegram_chat_id="-1001234", **kwargs)


def test_progress_sends_one_message_and_edits_it_throttled(sent):
    clock = FakeClock()
    with common.Progress(progress_cfg(), "music-sorter", 3, min_interval=3, clock=clock) as p:
        p.advance("imported")          # within 3 s of the start message: no edit
        clock.now += 5
        p.advance("review")            # edit
        p.advance("imported")          # within 3 s of the last edit: no edit
        clock.now += 1
    calls = calls_of(sent)

    assert [m for m, _ in calls] == ["sendMessage", "editMessageText", "editMessageText"]
    assert calls[0][1]["text"] == "music-sorter: processing 3 item(s)\n░░░░░░░░░░ 0/3"
    assert calls[1][1] == {
        "chat_id": "-1001234",
        "message_id": "1",
        "text": "music-sorter: processing 3 item(s)\n███████░░░ 2/3\nimported 1 · review 1",
    }
    assert calls[2][1]["text"] == "music-sorter: done, 3 item(s) in 6s\n██████████ 3/3\nimported 2 · review 1"


def test_progress_marks_a_failed_run(sent):
    progress = common.Progress(progress_cfg(), "photo-sorter", 4, clock=FakeClock())
    with pytest.raises(RuntimeError), progress as p:
        p.advance("sorted")
        raise RuntimeError("boom")
    assert calls_of(sent)[-1][1]["text"].startswith("photo-sorter: stopped by an error after 1 of 4")


@pytest.mark.parametrize(
    ("cfg_kwargs", "total", "enabled"),
    [
        ({}, 0, True),                              # nothing to do
        ({"telegram_progress": False}, 5, True),    # progress messages turned off
        ({}, 5, False),                             # e.g. dry run
    ],
)
def test_progress_stays_silent(sent, cfg_kwargs, total, enabled):
    with common.Progress(progress_cfg(**cfg_kwargs), "t", total, enabled=enabled) as p:
        for _ in range(total):
            p.advance("x")
    assert sent == []


def test_progress_without_telegram_is_a_no_op(sent, monkeypatch):
    monkeypatch.delenv("MEDIA_INGEST_TELEGRAM_BOT_TOKEN", raising=False)
    with common.Progress(settings(), "t", 2) as p:
        p.advance("x")
    assert sent == []
