"""Use the local PAL dump read-only when available. Run with pytest klassets/."""

import io
from pathlib import Path

import pytest

from klassets import atlas

DISC = Path(__file__).resolve().parents[2] / "PAL" / "disc"
requires_disc = pytest.mark.skipif(
    not (DISC / "KLDATA1.BIN").is_file(), reason="Local PAL disc not available"
)


def test_pack_low_nibble_first():
    assert atlas._pack(bytes([7, 2, 1, 15])) == bytes([0x27, 0xF1])


def test_bad_fhm_range():
    file = io.BytesIO(bytes([1, 0, 0, 0, 255, 0, 0, 0]))
    with pytest.raises(ValueError):
        atlas._fhm(file, 0, 8)


@requires_disc
def test_menu_slots_and_cluts():
    common = atlas.system(DISC)
    assert len(common) == 55
    assert common[0, 26].offset == 0x139551F0
    assert common[0, 49].clut == 0x13969D80
    with (DISC / "KLDATA1.BIN").open("rb") as file:
        assert common[0, 49].read(file).getbbox() == (1, 2, 147, 19)
        assert atlas.system(DISC, 60)[10, 0].read(file).getbbox() == (3, 4, 585, 377)


@requires_disc
def test_localizations_only_change_expected_texture_pixels():
    slots = [slot for archive in (60, 68, 70, 199) for slot in atlas.system(DISC, archive).values()]
    languages = [dict(atlas.patches(DISC, lang)) for lang in ("ru", "uk", "be")]
    assert not list(atlas.patches(DISC, "en"))
    assert len(languages[0]) == 15
    assert len({data[0x13968468] for data in languages}) == 3
    assert len({data[0x13969750] for data in languages}) == 3
    for data in languages:
        assert data.keys() == atlas._CLEAN.keys()
        for offset, payload in data.items():
            containers = [
                s
                for s in slots
                if s.offset <= offset
                and offset + len(payload) <= s.offset + s.width * s.height * s.bits // 8
            ]
            assert len(containers) == 1
            assert all(
                offset + len(payload) <= s.clut or offset >= s.clut + (4 << s.bits) for s in slots
            )


def test_title_matches_pal_menu_and_button_names():
    from ps2launcher.devmenuitems import ITEMS

    for i, lang in enumerate(("ru", "uk", "be")):
        hello, button, title, *_ = atlas._TEXT[lang]
        assert title == ITEMS[0xC5][i]
        assert hello.upper() == ITEMS[0x20][i]
        assert button + " START" == ITEMS[0x21][i] == ITEMS[0x22][i]


@requires_disc
@pytest.mark.parametrize("lang", ["ru", "uk", "be"])
def test_shared_label_pixels_unchanged(lang):
    edits = dict(atlas.patches(DISC, lang))
    # Bytes per row and translated column limits, in bytes. The mark, dates,
    # owner, NAMCO and START lettering are already correct in all locales.
    regions = [
        (0x10CE2810, 592, 341, 538),
        (0x13969750, 74, 0, 39),
        *((0x10B9AEE0 + i * 0x2D240, 192, 40, 111) for i in range(5)),
    ]
    with (DISC / "KLDATA1.BIN").open("rb") as file:
        for offset, stride, left, right in regions:
            data = edits[offset]
            original = atlas._read(file, offset, len(data))
            assert data != original
            for row in range(0, len(data), stride):
                assert data[row : row + left] == original[row : row + left]
                assert data[row + right : row + stride] == original[row + right : row + stride]
        for start, copy in [(0x10C62F20, 0x1149FA20), (0x10C634F0, 0x1149FFF0)]:
            assert edits[start] == edits[copy]
            sign = edits[start]
            original = atlas._read(file, start, len(sign))
            assert sign[:44] == original[:44] and sign[-44:] == original[-44:]


@requires_disc
def test_tampered_range_is_rejected(monkeypatch):
    # Simulate one modified byte in memory only, without editing the disc.
    changes = list(atlas.patches(DISC, "ru"))
    read = atlas._read

    def corrupted(file, offset, size):
        data = read(file, offset, size)
        if offset == 0x13969750:
            return bytes([data[0] ^ 1]) + data[1:]
        return data

    monkeypatch.setattr(atlas, "_read", corrupted)
    with (DISC / "KLDATA1.BIN").open("rb") as file, pytest.raises(ValueError, match="13969750"):
        atlas._validate(file, changes)
