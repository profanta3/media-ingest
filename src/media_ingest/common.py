"""Shared utilities: polling loop, settle tracking, hashing, and Telegram alerts."""

from __future__ import annotations

import hashlib
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from media_ingest.config import CommonSettings

TELEGRAM_API = "https://api.telegram.org"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def send_alert(message: str, title: str, cfg: CommonSettings) -> None:
    """Send a plain-text Telegram message; a no-op unless bot token and chat ID are set.

    Failures are logged and swallowed, so alerting never breaks a sorter run. The bot
    token is part of the request URL, so it is never included in log output.
    """
    token = cfg.telegram_bot_token.get_secret_value()
    if not token or not cfg.telegram_chat_id:
        return
    data = urllib.parse.urlencode(
        {"chat_id": cfg.telegram_chat_id, "text": f"{title}: {message}"}
    ).encode("utf-8")
    req = urllib.request.Request(f"{TELEGRAM_API}/bot{token}/sendMessage", data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15):
            pass
    except urllib.error.HTTPError as exc:
        print(f"[warn] telegram alert failed: HTTP {exc.code}")
    except OSError as exc:  # URLError, timeouts, connection errors
        print(f"[warn] telegram alert failed: {type(exc).__name__}")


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


def run_polling_loop(name: str, interval: int, fn: Callable[[], None], once: bool = False) -> None:
    print(f"[info] Starting {name} (interval={interval}s, once={once})")
    while True:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - a long-running service must survive any run error
            print(f"[error] {name} run failed: {exc}")
        if once:
            break
        time.sleep(interval)
