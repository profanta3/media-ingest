"""Shared utilities: polling loop, settle tracking, hashing, and Telegram alerts."""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Self

from media_ingest.config import CommonSettings

TELEGRAM_API = "https://api.telegram.org"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def telegram_enabled(cfg: CommonSettings) -> bool:
    return bool(cfg.telegram_bot_token.get_secret_value() and cfg.telegram_chat_id)


def _telegram(cfg: CommonSettings, method: str, params: dict[str, str | int]) -> dict | None:
    """Call a Telegram Bot API method; returns its `result`, or None if off or failed.

    Failures are logged and swallowed, so Telegram never breaks a sorter run. The bot
    token is part of the request URL, so it is never included in log output.
    """
    if not telegram_enabled(cfg):
        return None
    token = cfg.telegram_bot_token.get_secret_value()
    data = urllib.parse.urlencode({"chat_id": cfg.telegram_chat_id, **params}).encode("utf-8")
    req = urllib.request.Request(f"{TELEGRAM_API}/bot{token}/{method}", data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        print(f"[warn] telegram {method} failed: HTTP {exc.code}")
        return None
    except (OSError, ValueError) as exc:  # URLError, timeouts, connection errors, bad JSON
        print(f"[warn] telegram {method} failed: {type(exc).__name__}")
        return None
    result = body.get("result") if isinstance(body, dict) else None
    return result if isinstance(result, dict) else None


def send_alert(message: str, title: str, cfg: CommonSettings) -> None:
    """Send a plain-text Telegram message; a no-op unless bot token and chat ID are set."""
    _telegram(cfg, "sendMessage", {"text": f"{title}: {message}"})


class Progress:
    """One Telegram message per sorter run, edited in place as items are processed.

    Use as a context manager around the processing loop and call `advance(outcome)` once per
    item. Edits are throttled to one every `min_interval` seconds (the final state is always
    sent). Edits don't trigger phone notifications, so review alerts stay separate messages.
    A no-op when Telegram or progress messages are off, or when there is nothing to do.
    """

    BAR_WIDTH = 10

    def __init__(
        self,
        cfg: CommonSettings,
        title: str,
        total: int,
        *,
        enabled: bool = True,
        min_interval: float = 3.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cfg = cfg
        self.title = title
        self.total = total
        self.enabled = enabled and total > 0 and cfg.telegram_progress and telegram_enabled(cfg)
        self.min_interval = min_interval
        self.clock = clock
        self.done = 0
        self.outcomes: Counter[str] = Counter()
        self._message_id: int | None = None
        self._sent_text = ""
        self._last_edit = 0.0
        self._started = 0.0

    def render(self, state: str = "running") -> str:
        filled = round(self.BAR_WIDTH * self.done / self.total) if self.total else self.BAR_WIDTH
        bar = "█" * filled + "░" * (self.BAR_WIDTH - filled)
        head = {
            "running": f"{self.title}: processing {self.total} item(s)",
            "done": f"{self.title}: done, {self.total} item(s) in {self._elapsed()}",
            "failed": f"{self.title}: stopped by an error after {self.done} of {self.total}",
        }[state]
        lines = [head, f"{bar} {self.done}/{self.total}"]
        if self.outcomes:
            lines.append(" · ".join(f"{k} {v}" for k, v in sorted(self.outcomes.items())))
        return "\n".join(lines)

    def _elapsed(self) -> str:
        seconds = int(self.clock() - self._started)
        return f"{seconds // 60}m {seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"

    def _edit(self, text: str) -> None:
        if self._message_id is None or text == self._sent_text:
            return  # Telegram rejects edits that don't change the text
        _telegram(self.cfg, "editMessageText", {"message_id": self._message_id, "text": text})
        self._sent_text = text
        self._last_edit = self.clock()

    def __enter__(self) -> Self:
        self._started = self.clock()
        if self.enabled:
            text = self.render()
            result = _telegram(self.cfg, "sendMessage", {"text": text})
            if result and isinstance(result.get("message_id"), int):
                self._message_id = result["message_id"]
                self._sent_text = text
                self._last_edit = self.clock()
        return self

    def advance(self, outcome: str) -> None:
        self.done += 1
        self.outcomes[outcome] += 1
        if self.clock() - self._last_edit >= self.min_interval:
            self._edit(self.render())

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._edit(self.render("failed" if exc_type else "done"))


class SettleTracker:
    """Tracks file sizes across polling runs to avoid picking up half-copied files."""

    def __init__(self, settle_seconds: int) -> None:
        self.settle_seconds = settle_seconds
        self._seen_sizes: dict[Path, int] = {}

    def is_file_settled(self, path: Path, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        try:
            st = path.stat()
        except FileNotFoundError:
            self._seen_sizes.pop(path, None)
            return False

        prev_size = self._seen_sizes.get(path)
        self._seen_sizes[path] = st.st_size
        if (now - st.st_mtime) < self.settle_seconds:
            return False
        # Settled only if the size didn't change since the previous run (or this is the first look).
        return prev_size is None or prev_size == st.st_size

    def is_entry_settled(self, entry: Path, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        if entry.is_file():
            return self.is_file_settled(entry, now=now)
        files = [p for p in entry.rglob("*") if p.is_file()]
        if not files:
            try:
                return (now - entry.stat().st_mtime) >= self.settle_seconds
            except FileNotFoundError:
                return False
        return all(self.is_file_settled(p, now=now) for p in files)

    def prune_missing(self) -> None:
        for tracked in list(self._seen_sizes):
            if not tracked.exists():
                self._seen_sizes.pop(tracked, None)


def remove_empty_dirs(root: Path) -> None:
    for dirpath, _, _ in os.walk(root, topdown=False):
        p = Path(dirpath)
        if p == root:
            continue
        try:
            p.rmdir()
        except OSError:
            pass


def run_polling_loop(
    name: str,
    interval: int,
    fn: Callable[[], None],
    once: bool = False,
    prepare: Callable[[], None] | None = None,
) -> None:
    """Run fn every interval seconds. `prepare` runs before each pass (e.g. ensure_dirs);
    if it fails, that pass is skipped and logged like any other run error."""
    print(f"[info] Starting {name} (interval={interval}s, once={once})")
    while True:
        try:
            if prepare is not None:
                prepare()
            fn()
        except Exception as exc:  # noqa: BLE001 - a long-running service must survive any run error
            print(f"[error] {name} run failed: {exc}")
        if once:
            break
        time.sleep(interval)
