"""Runs the real exiftool, so key naming between exiftool output and pick_date is tested.

Unit tests pass hand-built metadata dicts and can't catch a mismatch like exiftool's `-G1`
returning "ExifIFD:DateTimeOriginal" while pick_date looks up "EXIF:DateTimeOriginal".
Skipped when exiftool isn't installed (CI installs it).
"""

import base64
import datetime as dt
import shutil
import subprocess
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from media_ingest.dates import pick_date
from media_ingest.photos import read_exif_batch

pytestmark = pytest.mark.skipif(shutil.which("exiftool") is None, reason="exiftool not installed")

# 1x1 grayscale JPEG without any metadata
TINY_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABALDA4MChAODQ4SERATGCgaGBYWGDEjJR0oOjM9PDkzODdASFxOQERXRTc4"
    "UG1RV19iZ2hnPk1xeXBkeFxlZ2P/wAALCAABAAEBAREA/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QA"
    "tRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0"
    "NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2"
    "t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/9oACAEBAAA/APP6/9k="
)
BERLIN = ZoneInfo("Europe/Berlin")


def test_exif_date_with_offset_is_picked_from_real_exiftool_output(tmp_path: Path):
    # Same tag layout as a camera file, e.g. a Fujifilm RAF (date in the EXIF IFD + offset).
    img = tmp_path / "DSCF0837.jpg"
    img.write_bytes(TINY_JPEG)
    subprocess.run(
        [
            "exiftool", "-q", "-overwrite_original",
            "-EXIF:DateTimeOriginal=2025:08:09 13:37:19",
            "-EXIF:OffsetTimeOriginal=+02:00",
            str(img),
        ],
        check=True,
    )

    meta = read_exif_batch([img])[img]
    captured, source = pick_date(img, inbox=tmp_path, meta=meta, tz=BERLIN)

    assert source == "meta:EXIF:DateTimeOriginal"
    assert captured == dt.datetime(2025, 8, 9, 13, 37, 19, tzinfo=BERLIN)
