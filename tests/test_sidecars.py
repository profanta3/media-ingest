from pathlib import Path

from media_ingest.photos import group_sidecars, sidecar_target_name


def test_group_sidecars_both_styles_and_raw_preference():
    d = Path("/photos/_inbox/trip")
    raw = d / "IMG_0001.CR3"
    jpg = d / "IMG_0001.JPG"
    sc_ext = d / "IMG_0001.CR3.xmp"
    sc_stem = d / "IMG_0001.dop"
    orphan = d / "LONE.xmp"

    primaries, smap = group_sidecars([raw, jpg, sc_ext, sc_stem, orphan])
    assert raw in primaries
    assert jpg in primaries
    assert orphan in primaries
    assert set(smap[raw]) == {sc_ext, sc_stem}
    assert smap[jpg] == []
    assert smap[orphan] == []


def test_sidecar_target_naming():
    orig = Path("/photos/_inbox/IMG_0001.CR3")
    target = Path("/photos/library/RAW/2024/07/14/2024-07-14-183015-9f3a1c07.cr3")

    sc1 = Path("/photos/_inbox/IMG_0001.CR3.xmp")
    assert sidecar_target_name(target, orig, sc1) == Path(
        "/photos/library/RAW/2024/07/14/2024-07-14-183015-9f3a1c07.cr3.xmp"
    )

    sc2 = Path("/photos/_inbox/IMG_0001.XMP")
    assert sidecar_target_name(target, orig, sc2) == Path(
        "/photos/library/RAW/2024/07/14/2024-07-14-183015-9f3a1c07.xmp"
    )
