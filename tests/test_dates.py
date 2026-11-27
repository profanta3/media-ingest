import datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

from media_ingest.dates import is_valid_dt, parse_exif_datetime, pick_date

BERLIN = ZoneInfo("Europe/Berlin")
REF_NOW = dt.datetime(2026, 11, 27, 12, 0, 0, tzinfo=BERLIN)


def test_exif_local_date_not_double_shifted():
    parsed = parse_exif_datetime("2024:07:14 18:30:15", tz=BERLIN)
    assert parsed == dt.datetime(2024, 7, 14, 18, 30, 15, tzinfo=BERLIN)


def test_quicktime_utc_converted_to_berlin_summer():
    parsed = parse_exif_datetime("2024:07:14 16:30:15", tz=BERLIN, is_utc_tag=True)
    assert parsed == dt.datetime(2024, 7, 14, 18, 30, 15, tzinfo=BERLIN)


def test_exif_with_offset_converted():
    parsed = parse_exif_datetime("2024:07:14 12:30:15", tz=BERLIN, offset="-04:00")
    assert parsed == dt.datetime(2024, 7, 14, 18, 30, 15, tzinfo=BERLIN)


def test_sanity_rejects_camera_reset_and_future():
    assert not is_valid_dt(dt.datetime(2000, 1, 1, 0, 0, 0, tzinfo=BERLIN), BERLIN, now=REF_NOW)
    assert not is_valid_dt(dt.datetime(1970, 1, 1, 0, 0, 0, tzinfo=BERLIN), BERLIN, now=REF_NOW)
    assert not is_valid_dt(dt.datetime(1989, 12, 31, 23, 59, 0, tzinfo=BERLIN), BERLIN, now=REF_NOW)
    assert not is_valid_dt(dt.datetime(2027, 1, 1, 0, 0, 0, tzinfo=BERLIN), BERLIN, now=REF_NOW)


def test_filename_patterns_whatsapp_pixel_screenshot():
    inbox = Path("/photos/_inbox")
    cases = [
        ("IMG_20230514_181530.jpg", dt.datetime(2023, 5, 14, 18, 15, 30, tzinfo=BERLIN)),
        ("PXL_20230514_181530123.jpg", dt.datetime(2023, 5, 14, 18, 15, 30, tzinfo=BERLIN)),
        ("Screenshot_2023-05-14-18-15-30.png", dt.datetime(2023, 5, 14, 18, 15, 30, tzinfo=BERLIN)),
        ("WhatsApp Image 2023-05-14 at 18.15.30.jpeg", dt.datetime(2023, 5, 14, 18, 15, 30, tzinfo=BERLIN)),
    ]
    for name, expected in cases:
        got, src = pick_date(inbox / name, inbox=inbox, meta={}, tz=BERLIN, now=REF_NOW)
        assert got == expected
        assert src == "filename"


def test_folder_date_override():
    inbox = Path("/photos/_inbox")
    path = inbox / "date-2021-08-09" / "scan001.jpg"
    got, src = pick_date(path, inbox=inbox, meta={}, tz=BERLIN, now=REF_NOW)
    assert got == dt.datetime(2021, 8, 9, 12, 0, 0, tzinfo=BERLIN)
    assert src == "folder-override"


def test_missing_date_returns_none():
    inbox = Path("/photos/_inbox")
    got, src = pick_date(inbox / "random.png", inbox=inbox, meta={}, tz=BERLIN, now=REF_NOW)
    assert got is None
    assert src == "missing"
