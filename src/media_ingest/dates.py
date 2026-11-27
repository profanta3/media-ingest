"""Pure date extraction, timezone handling, and sanity checks for photos/videos."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from zoneinfo import ZoneInfo

BAD_DATES = {
    dt.date(1970, 1, 1),
    dt.date(2000, 1, 1),
    dt.date(2001, 1, 1),
}

FILENAME_PATTERNS = [
    # IMG_20230514_181530, PXL_20230514_181530123, VID_20230514_181530
    re.compile(
        r"(?:^|[^0-9])(199\d|20\d{2})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})(?:\d{3})?(?:[^0-9]|$)"
    ),
    # Screenshot_2023-05-14-18-15-30, 2023-05-14 18.15.30, 2023-05-14T18:15:30
    re.compile(
        r"(?:^|[^0-9])(199\d|20\d{2})-(\d{2})-(\d{2})[ _T-](\d{2})[.:-](\d{2})[.:-](\d{2})(?:[^0-9]|$)"
    ),
    # WhatsApp Image 2023-05-14 at 18.15.30
    re.compile(
        r"(199\d|20\d{2})-(\d{2})-(\d{2})\s+at\s+(\d{2})[.:](\d{2})[.:](\d{2})"
    ),
]

# Metadata date tags in priority order: (tag, use OFFSET_TAG, stored in UTC).
# These names are both what photos.read_exif_batch requests from exiftool and the JSON keys
# pick_date looks up. That only lines up with exiftool's `-G0` (family-0 group names):
# `-G1` would return e.g. "ExifIFD:DateTimeOriginal" and no EXIF date would ever match.
OFFSET_TAG = "EXIF:OffsetTimeOriginal"
DATE_TAGS: list[tuple[str, bool, bool]] = [
    ("EXIF:DateTimeOriginal", True, False),
    ("EXIF:CreateDate", True, False),
    ("XMP:DateCreated", False, False),
    ("PNG:CreationTime", False, False),
    ("QuickTime:CreateDate", False, True),
]
EXIFTOOL_TAGS = [tag for tag, _, _ in DATE_TAGS] + [OFFSET_TAG]

FOLDER_DATE_RE = re.compile(r"^date-(\d{4})-(\d{2})-(\d{2})$")

EXIF_DT_RE = re.compile(
    r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?$"
)


def is_valid_dt(
    candidate: dt.datetime,
    tz: ZoneInfo,
    now: dt.datetime | None = None,
) -> bool:
    ref_now = (now or dt.datetime.now(tz)) + dt.timedelta(days=1)
    cand_aware = candidate if candidate.tzinfo else candidate.replace(tzinfo=tz)
    return (
        1990 <= cand_aware.year <= ref_now.year
        and cand_aware <= ref_now
        and cand_aware.date() not in BAD_DATES
    )


def parse_exif_datetime(
    raw_val: str | None,
    tz: ZoneInfo,
    offset: str | None = None,
    is_utc_tag: bool = False,
) -> dt.datetime | None:
    if not raw_val or not isinstance(raw_val, str):
        return None
    m = EXIF_DT_RE.match(raw_val.strip())
    if not m:
        return None
    y, mo, d, h, mi, s, tz_part = m.groups()
    try:
        parsed = dt.datetime(int(y), int(mo), int(d), int(h), int(mi), int(s))
    except ValueError:
        return None

    tz_str = tz_part or offset
    if tz_str:
        tz_str = "+00:00" if tz_str == "Z" else tz_str
        if re.match(r"^[+-]\d{4}$", tz_str):
            tz_str = f"{tz_str[:3]}:{tz_str[3:]}"
        try:
            tz_info = dt.datetime.fromisoformat(f"2000-01-01T00:00:00{tz_str}").tzinfo
            return parsed.replace(tzinfo=tz_info).astimezone(tz)
        except ValueError:
            pass
    if is_utc_tag:
        return parsed.replace(tzinfo=dt.UTC).astimezone(tz)
    return parsed.replace(tzinfo=tz)


def pick_date(
    path: Path,
    inbox: Path,
    meta: dict,
    tz: ZoneInfo,
    allow_mtime_fallback: bool = False,
    now: dt.datetime | None = None,
) -> tuple[dt.datetime | None, str]:
    # 1. Metadata tags (priority order)
    offset = meta.get(OFFSET_TAG)
    for key, uses_offset, is_utc in DATE_TAGS:
        if key in meta:
            off = offset if uses_offset else None
            parsed = parse_exif_datetime(str(meta[key]), tz=tz, offset=off, is_utc_tag=is_utc)
            if parsed and is_valid_dt(parsed, tz=tz, now=now):
                return parsed, f"meta:{key}"

    # 2. Filename patterns
    for pat in FILENAME_PATTERNS:
        m = pat.search(path.name)
        if m:
            try:
                parsed = dt.datetime(*map(int, m.groups()), tzinfo=tz)
                if is_valid_dt(parsed, tz=tz, now=now):
                    return parsed, "filename"
            except ValueError:
                pass

    # 3. Folder override: _inbox/.../date-YYYY-MM-DD/...
    try:
        rel_parents = path.relative_to(inbox).parents
    except ValueError:
        rel_parents = ()
    for parent in rel_parents:
        m = FOLDER_DATE_RE.match(parent.name)
        if m:
            try:
                parsed = dt.datetime(
                    int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, 0, 0, tzinfo=tz
                )
                if is_valid_dt(parsed, tz=tz, now=now):
                    return parsed, "folder-override"
            except ValueError:
                pass

    # 4. Optional mtime fallback
    if allow_mtime_fallback and path.exists():
        parsed = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=tz)
        if is_valid_dt(parsed, tz=tz, now=now):
            return parsed, "mtime"

    return None, "missing"
