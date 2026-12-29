"""PAL sprite-index checks, independent of the ISO and the compiled runner."""

from ps2launcher.devletters import mapping
from ps2launcher.devworld import ITEMS


def test_world_rows_have_only_the_assigned_pal_ids():
    # 04D, 101 and 10C have no strings. The separate timer and save keyboard
    # tables handle the gaps 110..112 and 14C..14F respectively.
    slots = set(range(0x04C, 0x076)) | set(range(0x0CA, 0x110))
    slots |= set(range(0x113, 0x14C)) | set(range(0x150, 0x155))
    assert ITEMS.keys() == slots - {0x04D, 0x101, 0x10C}


def test_world_glyphs():
    fonts = [mapping(lang) for lang in ("ru", "uk", "be")]
    for slot, texts in ITEMS.items():
        assert len(texts) == 3
        for font, text in zip(fonts, texts, strict=True):
            assert text.strip()
            assert not set(text).difference(font), (hex(slot), text)
            assert text.startswith(":") == (
                0x104 <= slot <= 0x10F and slot != 0x10B or slot == 0x151
            )


def test_location_indexes_and_visits():
    for index in range(26):
        assert ITEMS[0x113 + index] == ITEMS[0x056 + index]
    for visit, slot in enumerate((0x12F, 0x132, 0x137, 0x13D, 0x142), start=1):
        assert ITEMS[slot] == tuple(f"{name} {visit}" for name in ITEMS[0x06F])
    for scene, area in (
        (0x131, 0x050),
        (0x136, 0x051),
        (0x13B, 0x052),
        (0x141, 0x053),
        (0x146, 0x054),
        (0x149, 0x065),
    ):
        assert ITEMS[scene] == ITEMS[area]
