import os
import time

from media_ingest.common import SettleTracker


def test_file_settles_only_when_old_enough_and_size_stable(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"1234")
    old = time.time() - 1000
    os.utime(f, (old, old))
    tracker = SettleTracker(settle_seconds=600)

    assert tracker.is_file_settled(f)  # first look, old enough

    f.write_bytes(b"123456")  # still being copied: size changed
    os.utime(f, (old, old))
    assert not tracker.is_file_settled(f)
    assert tracker.is_file_settled(f)  # size stable since the previous run


def test_recent_file_is_not_settled(tmp_path):
    f = tmp_path / "b.bin"
    f.write_bytes(b"x")
    assert not SettleTracker(settle_seconds=600).is_file_settled(f)
