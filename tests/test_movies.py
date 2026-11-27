from pathlib import Path

from media_ingest.movies import (
    extract_tmdb_id,
    find_main_videos,
    match_exact_candidate,
    normalize_title,
)


def test_extract_tmdb_id_variants():
    assert extract_tmdb_id("Dune (2021) [tmdbid=438631]") == 438631
    assert extract_tmdb_id("Dune tmdbid-438631") == 438631
    assert extract_tmdb_id("Dune {tmdb-438631}") == 438631
    assert extract_tmdb_id("Dune (2021)", "dune.tmdb-438631.mkv") == 438631
    assert extract_tmdb_id("Dune (2021)") is None


def test_normalize_title_handles_accents_and_punctuation():
    assert normalize_title("Amélie: Le Fabuleux Destin!") == "amelielefabuleuxdestin"


def test_match_exact_candidate_uses_year_and_alternates():
    results = [
        {"title": "The Matrix", "year": 1999, "alternateTitles": [{"title": "Matrix"}]},
        {"title": "The Matrix", "year": 2021, "alternateTitles": []},
    ]
    assert len(match_exact_candidate(results, "Matrix", 1999)) == 1
    assert len(match_exact_candidate(results, "The Matrix", 1999)) == 1
    assert len(match_exact_candidate(results, "The Matrix", 2000)) == 0


def test_find_main_videos_skips_small_sample(tmp_path: Path):
    folder = tmp_path / "Movie (2024)"
    folder.mkdir()
    main = folder / "Movie.2024.1080p.mkv"
    main.write_bytes(b"0" * 1024)
    sample = folder / "movie-sample.mkv"
    sample.write_bytes(b"0" * 1024)  # < 300 MB -> ignored
    sub = folder / "Movie.2024.en.srt"
    sub.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n")

    videos = find_main_videos(folder)
    assert videos == [main]
