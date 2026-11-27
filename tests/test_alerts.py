import urllib.error
import urllib.parse

import pytest

from media_ingest import common
from media_ingest.config import CommonSettings


class FakeResponse:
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
