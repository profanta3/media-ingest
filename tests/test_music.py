import os
import time
from pathlib import Path

import pytest
from pydantic import SecretStr

from media_ingest import music
from media_ingest.common import SettleTracker
from media_ingest.config import MusicSettings
from media_ingest.music import (
    ImportResult,
    find_audio_files,
    import_args,
    run_once,
    summarize_output,
    tags_from_filename,
)

MBID = "0f2c5c6e-1c34-4b3a-9a37-2a6a3b7c8d9e"


@pytest.fixture
def cfg(tmp_path: Path) -> MusicSettings:
    for d in ("_inbox", "_review", "_trash"):
        (tmp_path / d).mkdir()
    return MusicSettings(
        inbox=tmp_path / "_inbox",
        review=tmp_path / "_review",
        trash=tmp_path / "_trash",
        beets_dir=tmp_path / "beets",
        settle=0,
    )


def make_album(inbox: Path, name: str, tracks: int = 2, extras: tuple[str, ...] = ()) -> Path:
    album = inbox / name
    album.mkdir()
    for i in range(1, tracks + 1):
        (album / f"{i:02d} Track.flac").write_bytes(b"fLaC")
    for extra in extras:
        (album / extra).write_text("x")
    return album


class FakeImporter:
    """Stands in for `beet import`: either moves the audio away or leaves it."""

    def __init__(self, import_audio: bool, returncode: int = 0, output: str = "") -> None:
        self.import_audio = import_audio
        self.returncode = returncode
        self.output = output
        self.calls: list[list[str]] = []

    def __call__(self, cfg: MusicSettings, args: list[str]) -> ImportResult:
        self.calls.append(args)
        if self.import_audio:
            for f in find_audio_files(Path(args[-1])):
                f.unlink()
        return ImportResult(self.returncode, self.output)


def test_import_args_plain_and_hints(tmp_path):
    assert import_args(tmp_path / "Album") == ["import", "-q", "-m", "-I", str(tmp_path / "Album")]
    assert import_args(tmp_path / f"Album mbid-{MBID}")[4:6] == ["-S", MBID]
    assert "-A" in import_args(tmp_path / "Bootleg [asis]")
    singles = import_args(tmp_path / "Misc [SINGLES]")
    assert "-s" in singles and "-A" not in singles
    for name in ("singles", "Singles", "single", "singles [asis]"):
        assert "-s" in import_args(tmp_path / name), name
    assert "-s" not in import_args(tmp_path / "Best of Singles 1990")  # an album title, not a hint
    assert import_args(tmp_path / "a.mp3", singleton=True)[-2:] == ["-s", str(tmp_path / "a.mp3")]


def test_strong_match_trashes_leftovers(cfg):
    make_album(cfg.inbox, "Artist - Album", extras=("album.cue", "rip.log"))
    importer = FakeImporter(import_audio=True)
    run_once(cfg, SettleTracker(0), importer=importer)

    assert len(importer.calls) == 1
    assert not (cfg.inbox / "Artist - Album").exists()
    leftovers = cfg.trash / "leftovers" / "Artist - Album"
    assert sorted(p.name for p in leftovers.iterdir()) == ["album.cue", "rip.log"]
    assert not any(cfg.review.iterdir())


def test_weak_match_goes_to_review_with_output(cfg):
    make_album(cfg.inbox, "Unknown Album")
    run_once(cfg, SettleTracker(0), importer=FakeImporter(False, output="Skipping.\n"))

    dest = cfg.review / "Unknown Album"
    assert len(find_audio_files(dest)) == 2
    reason = (dest / "REASON.txt").read_text()
    assert "left 2 of 2 track(s)" in reason
    assert "Skipping." in reason


def test_beets_failure_with_nothing_left_still_reviews(cfg):
    make_album(cfg.inbox, "Crashed", extras=("cover.jpg",))
    run_once(cfg, SettleTracker(0), importer=FakeImporter(True, returncode=1, output="Traceback"))

    reason = (cfg.review / "Crashed" / "REASON.txt").read_text()
    assert "exited with status 1" in reason


def test_no_audio_goes_to_review(cfg):
    (cfg.inbox / "Scans").mkdir()
    (cfg.inbox / "Scans" / "booklet.pdf").write_text("x")
    (cfg.inbox / "notes.txt").write_text("x")
    importer = FakeImporter(True)
    run_once(cfg, SettleTracker(0), importer=importer)

    assert importer.calls == []
    assert "No audio files" in (cfg.review / "Scans" / "REASON.txt").read_text()
    assert "No audio files" in (cfg.review / "notes.txt.REASON.txt").read_text()


def test_loose_audio_file_is_imported_as_single(cfg):
    single = cfg.inbox / "Alligatoah - Willst du.mp3"
    single.write_bytes(b"ID3")
    importer = FakeImporter(True)
    run_once(cfg, SettleTracker(0), importer=importer)

    assert importer.calls == [["import", "-q", "-m", "-I", "-s", str(single)]]
    assert not single.exists()
    assert not any(cfg.review.iterdir())


def test_weak_single_goes_to_review_with_reason_next_to_it(cfg):
    single = cfg.inbox / "Unknown - Track.mp3"
    single.write_bytes(b"ID3")
    run_once(cfg, SettleTracker(0), importer=FakeImporter(False, output="Skipping.\n"))

    assert (cfg.review / "Unknown - Track.mp3").exists()
    assert "Skipping." in (cfg.review / "Unknown - Track.mp3.REASON.txt").read_text()


def test_dry_run_touches_nothing(cfg):
    album = make_album(cfg.inbox, "Album")
    dry = cfg.model_copy(update={"dry_run": True})
    importer = FakeImporter(True)
    run_once(dry, SettleTracker(0), importer=importer)

    assert importer.calls == []
    assert len(find_audio_files(album)) == 2


def test_unsettled_entries_are_skipped(cfg):
    make_album(cfg.inbox, "Still Copying")
    importer = FakeImporter(True)
    run_once(cfg, SettleTracker(3600), importer=importer)
    assert importer.calls == []


# Shape of real `beet -v import -q` output for an album that was skipped (abridged).
BEETS_VERBOSE_SKIP = """\
Loading plugins: chroma, musicbrainz
Sending event: import_task_start
Search terms: Die \u00c4rzte - Schrei nach Liebe
Candidate: Die \u00c4rzte - Schrei nach Liebe (29524535-8810-45ef-a1a7-081f550cfbfe) from MusicBrainz
Sending event: mb_album_extract
Success. Distance: 0.14
Candidate: Die \u00c4rzte - Schrei nach Liebe (8e649027-ec2e-41c5-91af-84cfdd5123bd) from MusicBrainz
Duplicate.
\x1b[1;34m/music/_inbox/1993 - Schrei nach Liebe\x1b[39;49;00m \x1b[1;34m(4 items)\x1b[39;49;00m
Skipping.
"""


def test_summarize_output_keeps_decisions_and_strips_colors():
    summary = summarize_output(BEETS_VERBOSE_SKIP)
    assert "\x1b" not in summary
    assert "Sending event" not in summary and "Loading plugins" not in summary
    assert summary.splitlines() == [
        "Search terms: Die \u00c4rzte - Schrei nach Liebe",
        "Candidate: Die \u00c4rzte - Schrei nach Liebe (29524535-8810-45ef-a1a7-081f550cfbfe) from MusicBrainz",
        "Success. Distance: 0.14",
        "Candidate: Die \u00c4rzte - Schrei nach Liebe (8e649027-ec2e-41c5-91af-84cfdd5123bd) from MusicBrainz",
        "Duplicate.",
        "Skipping.",
    ]


def test_summarize_output_explains_library_duplicates():
    output = (
        "Loading plugins: chroma\nSending event: import_task_created\n/music/_inbox/Bootleg [asis]\n"
        "found duplicates: [1]\ndefault action for duplicates: s\nSending event: cli_exit\n"
    )
    assert summarize_output(output).splitlines() == [
        "found duplicates: [1]",
        "default action for duplicates: s",
    ]


def test_summarize_output_falls_back_to_plain_tail():
    assert summarize_output("\x1b[1msomething unexpected\x1b[0m") == "something unexpected"


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("Alligatoah - Willst du.mp3", ("Alligatoah", "Willst du")),
        ("Some Creator - My Song [dQw4w9WgXcQ].opus", ("Some Creator", "My Song")),
        ("Just A Title [dQw4w9WgXcQ].m4a", ("", "Just A Title")),
        ("Title - .mp3", ("", "Title -")),
    ],
)
def test_tags_from_filename(filename, expected):
    assert tags_from_filename(Path(filename)) == expected


def test_asis_fills_only_missing_tags(tmp_path):
    mediafile = pytest.importorskip("mediafile")
    import wave

    from media_ingest.music import fill_missing_tags_from_filenames

    folder = tmp_path / "singles [asis]"
    folder.mkdir()
    untagged = folder / "Some Creator - My Song [dQw4w9WgXcQ].wav"
    tagged = folder / "Wrong - Name.wav"
    for path in (untagged, tagged):
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000), w.writeframes(b"\0\0" * 800)
    keep = mediafile.MediaFile(str(tagged))
    keep.artist, keep.title = "Real Artist", "Real Title"
    keep.save()

    fill_missing_tags_from_filenames(folder)

    filled = mediafile.MediaFile(str(untagged))
    assert (filled.artist, filled.title) == ("Some Creator", "My Song")
    kept = mediafile.MediaFile(str(tagged))
    assert (kept.artist, kept.title) == ("Real Artist", "Real Title")


def test_run_reports_progress_and_review_alert_via_telegram(cfg, monkeypatch):
    import json
    import urllib.parse

    from media_ingest import common

    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({"ok": True, "result": {"message_id": 7}}).encode()

    def fake_urlopen(req, timeout):
        params = dict(urllib.parse.parse_qsl(req.data.decode()))
        requests.append((req.full_url.rsplit("/", 1)[1], params.get("text", "")))
        return Response()

    monkeypatch.setattr(common.urllib.request, "urlopen", fake_urlopen)
    tg_cfg = cfg.model_copy(update={"telegram_bot_token": SecretStr("1:x"), "telegram_chat_id": "5"})
    make_album(cfg.inbox, "A Good Album")
    make_album(cfg.inbox, "B Unknown Album")

    class OnlyFirstImports(FakeImporter):
        def __call__(self, cfg, args):
            self.import_audio = "Good" in args[-1]
            return super().__call__(cfg, args)

    run_once(tg_cfg, SettleTracker(0), importer=OnlyFirstImports(True))

    methods = [m for m, _ in requests]
    assert methods[0] == "sendMessage" and "processing 2 item(s)" in requests[0][1]
    assert methods[-2] == "editMessageText"
    assert "done, 2 item(s)" in requests[-2][1] and "imported 1 · review 1" in requests[-2][1]
    assert requests[-1] == ("sendMessage", "music-sorter: 1 item(s) moved to music/_review.")


def test_singles_folder_stays_and_tracks_are_handled_one_by_one(cfg, monkeypatch):
    # Tag writing needs beets' mediafile (music extra) and has its own test; record calls here.
    filled = []
    monkeypatch.setattr(music, "fill_missing_tags_from_filenames", filled.append)
    folder = cfg.inbox / "singles [asis]"
    folder.mkdir()
    good = folder / "Some Creator - Good Song.mp3"
    bad = folder / "Unknown - Bad Song.mp3"
    for track in (good, bad):
        track.write_bytes(b"ID3")
    (folder / "notes.txt").write_text("keep me")

    class OnlyGoodImports(FakeImporter):
        def __call__(self, cfg, args):
            self.import_audio = "Good" in args[-1]
            return super().__call__(cfg, args)

    importer = OnlyGoodImports(True)
    run_once(cfg, SettleTracker(0), importer=importer)

    # one beets run per track, as an as-is single, with missing tags filled first
    assert sorted(c[-1] for c in importer.calls) == [str(good), str(bad)]
    assert sorted(filled) == [good, bad]
    assert all(c[4:6] == ["-A", "-s"] for c in importer.calls)
    # the folder stays (with its non-audio file); only the failed track moved to review
    assert folder.is_dir() and not good.exists() and not bad.exists()
    assert (folder / "notes.txt").read_text() == "keep me"
    assert (cfg.review / "singles [asis]" / bad.name).exists()
    assert "left 1 of 1" in (cfg.review / "singles [asis]" / f"{bad.name}.REASON.txt").read_text()
    assert not (cfg.trash / "leftovers").exists()


def test_empty_singles_folder_is_left_alone(cfg):
    (cfg.inbox / "singles").mkdir()
    importer = FakeImporter(True)
    run_once(cfg, SettleTracker(0), importer=importer)
    assert importer.calls == [] and (cfg.inbox / "singles").is_dir()
    assert not any(cfg.review.iterdir())


def test_mbid_in_file_name_inside_singles_folder(cfg):
    folder = cfg.inbox / "singles"
    folder.mkdir()
    track = folder / f"Artist - Title mbid-{MBID}.mp3"
    track.write_bytes(b"ID3")
    importer = FakeImporter(True)
    run_once(cfg, SettleTracker(0), importer=importer)
    assert importer.calls[0][4:7] == ["-S", MBID, "-s"]


def test_nested_singles_folder(cfg, monkeypatch):
    filled = []
    monkeypatch.setattr(music, "fill_missing_tags_from_filenames", filled.append)
    root = cfg.inbox / "singles"
    good = root / "Old Collection" / "Lieder A-K" / "Alligatoah - Willst du.mp3"
    bad = root / "Old Collection" / "Unknown" / "Nobody - Nothing.mp3"
    channel = root / "Some Channel [asis]" / "Some Creator - My Song.mp3"
    for track in (good, bad, channel):
        track.parent.mkdir(parents=True, exist_ok=True)
        track.write_bytes(b"ID3")
    (root / "Old Collection" / "Lieder A-K" / "cover.jpg").write_bytes(b"jpg")

    class NobodyFails(FakeImporter):
        def __call__(self, cfg, args):
            self.import_audio = "Nobody" not in args[-1]
            return super().__call__(cfg, args)

    importer = NobodyFails(True)
    run_once(cfg, SettleTracker(0), importer=importer)

    by_track = {c[-1]: c for c in importer.calls}
    assert set(by_track) == {str(good), str(bad), str(channel)}
    assert "-A" in by_track[str(channel)] and "-A" not in by_track[str(good)]  # subfolder hint
    assert filled == [channel]
    # failed track keeps its relative path under _review
    assert (cfg.review / "singles" / "Old Collection" / "Unknown" / bad.name).exists()
    # emptied subfolders are gone, a folder with a non-audio file and the root stay
    assert not (root / "Some Channel [asis]").exists()
    assert not (root / "Old Collection" / "Unknown").exists()
    assert (root / "Old Collection" / "Lieder A-K" / "cover.jpg").exists()
    assert root.is_dir()


def test_recent_empty_subfolder_is_kept(tmp_path):
    from media_ingest.music import remove_empty_subfolders

    root = tmp_path / "singles"
    (root / "being copied").mkdir(parents=True)
    remove_empty_subfolders(root, settle_seconds=300)
    assert (root / "being copied").is_dir()
    remove_empty_subfolders(root, settle_seconds=300, now=time.time() + 301)
    assert not (root / "being copied").exists() and root.is_dir()


def _tracks(folder: Path, n: int = 2) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        (folder / f"{i:02d} Track.flac").write_bytes(b"fLaC")
    return folder


def test_album_units(tmp_path):
    from media_ingest.music import album_units

    album = _tracks(tmp_path / "Thriller")
    assert album_units(album) == [album]

    multi = tmp_path / "Bad (Deluxe)"
    _tracks(multi / "CD1"), _tracks(multi / "CD2")
    assert album_units(multi) == [multi]  # disc folders stay one album

    collection = tmp_path / "Old Collection"
    a = _tracks(collection / "Michael Jackson" / "1982 - Thriller")
    b = _tracks(collection / "Die Ärzte" / "1993 - Schrei nach Liebe")
    m = collection / "Michael Jackson" / "1987 - Bad"
    _tracks(m / "Disc 1"), _tracks(m / "Disc 2")
    (collection / "playlist.m3u").write_text("x")
    assert album_units(collection) == [b, a, m]

    siblings = tmp_path / "Siblings"
    _tracks(siblings / "Thriller CD1"), _tracks(siblings / "Thriller CD2")
    assert album_units(siblings) == [siblings]  # beets groups sibling disc folders

    assert album_units(_tracks(tmp_path / "empty-ish", 0)) == []


def test_collection_albums_are_imported_one_by_one(cfg, monkeypatch):
    filled = []
    monkeypatch.setattr(music, "fill_missing_tags_from_filenames", filled.append)
    collection = cfg.inbox / "Old Collection"
    good = _tracks(collection / "Michael Jackson" / "1982 - Thriller")
    bad = _tracks(collection / "Unknown" / "Weird Album")
    hinted = _tracks(collection / f"Michael Jackson/1987 - Bad mbid-{MBID}")
    bootleg = _tracks(collection / "Live [asis]" / "Bootleg")
    (collection / "playlist.m3u").write_text("x")
    (good / "cover.jpg").write_bytes(b"jpg")

    class WeirdFails(FakeImporter):
        def __call__(self, cfg, args):
            self.import_audio = "Weird" not in args[-1]
            return super().__call__(cfg, args)

    importer = WeirdFails(True)
    run_once(cfg, SettleTracker(0), importer=importer)

    by_path = {c[-1]: c for c in importer.calls}
    assert set(by_path) == {str(good), str(bad), str(hinted), str(bootleg)}  # one run per album
    assert by_path[str(hinted)][4:6] == ["-S", MBID]
    assert "-A" in by_path[str(bootleg)] and filled == [bootleg]  # hint from a parent folder
    assert "-s" not in by_path[str(good)]
    # the failed album keeps its relative path under _review, with its own REASON.txt
    reviewed = cfg.review / "Old Collection" / "Unknown" / "Weird Album"
    assert len(find_audio_files(reviewed)) == 2 and (reviewed / "REASON.txt").exists()
    # imported album's leftovers and, afterwards, the collection's leftovers go to _trash
    assert (cfg.trash / "leftovers" / "1982 - Thriller" / "cover.jpg").exists()
    assert (cfg.trash / "leftovers" / "Old Collection" / "playlist.m3u").exists()
    assert not collection.exists()


def test_collection_still_being_copied_is_not_cleaned_up(cfg):
    collection = cfg.inbox / "Old Collection"
    album = _tracks(collection / "1982 - Thriller")
    old = time.time() - 3600
    for p in (album, *album.iterdir()):
        os.utime(p, (old, old))
    (collection / "1987 - Bad").mkdir()  # just created, files still to come

    importer = FakeImporter(True)
    run_once(cfg.model_copy(update={"settle": 600}), SettleTracker(600), importer=importer)

    assert [c[-1] for c in importer.calls] == [str(album)]  # the settled album is imported
    assert (collection / "1987 - Bad").is_dir()  # the rest of the collection is left alone


def test_failed_leftover_cleanup_says_tracks_were_imported(cfg, monkeypatch):
    def denied(cfg, entry):
        raise PermissionError(13, "Permission denied", str(cfg.trash / "leftovers"))

    monkeypatch.setattr(music, "trash_leftovers", denied)
    make_album(cfg.inbox, "Thriller", extras=("cover.jpg",))
    run_once(cfg, SettleTracker(0), importer=FakeImporter(True))

    reason = (cfg.review / "Thriller" / "REASON.txt").read_text()
    assert reason.startswith("All 2 track(s) were imported into the library.")
    assert "Permission denied" in reason
