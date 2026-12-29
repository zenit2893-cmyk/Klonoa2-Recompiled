"""Verify the PAL menu text using only the launcher and an optional local ELF."""

import string
import struct
from pathlib import Path

import pytest

from ps2launcher.devletters import ALPHABETS, mapping, widths
from ps2launcher.devnotices import ITEMS, keyboard

LANGS = ("ru", "uk", "be")


@pytest.mark.parametrize("lang", LANGS)
def test_name_keys(lang):
    glyph = mapping(lang)
    pages = keyboard(lang)
    assert set(pages) == {350, 351, 352, 353}
    for key, page in pages.items():
        assert page[0] == 4 and page[-1] == 0
        assert len(page) == 92
        cells = page[1:-1]
        assert all(code == -20 or 1 <= code <= 133 for code in cells)
        alphabet = ALPHABETS[lang] + string.ascii_uppercase
        if key % 2:
            alphabet = alphabet.lower()
        assert all(glyph[c] in cells[:54] for c in alphabet)
        assert cells[54:64] == [glyph[c] for c in "1234567890"]
        # 0x184AFC draws 9 columns by 10 rows from index 1. 0x17CE20 reads
        # the same offset as a signed halfword on button press.
        packed = struct.pack("<92h", *page)
        for row in range(10):
            for col in range(9):
                index = row * 9 + col
                assert struct.unpack_from("<h", packed, index * 2 + 2)[0] == cells[index]


@pytest.mark.parametrize("lang", LANGS)
def test_notice_chars(lang):
    glyph = mapping(lang)
    assert set(range(35, 72)) <= ITEMS.keys()
    assert set(range(192, 195)) <= ITEMS.keys()
    for words in ITEMS.values():
        assert len(words) == 3
        text = words[LANGS.index(lang)]
        assert text.strip() and not (set(text) - glyph.keys() - {"\n"})


def test_pal_dialog_records_and_widths():
    path = Path(__file__).resolve().parents[2] / "PAL" / "SCES_503.54"
    if not path.is_file():
        pytest.skip("Optional PAL disc executable is unavailable")
    elf = path.read_bytes()
    offset = struct.unpack_from("<I", elf, 28)[0]
    kind, start, base, _, size = struct.unpack_from("<5I", elf, offset)
    assert kind == 1 and base == 0x100000
    data = bytes(base) + elf[start : start + size]

    def word(addr):
        return struct.unpack_from("<I", data, addr)[0]

    dialogs = {word(word(0x376D00 + i * 4) + 8) for i in range(34)}
    assert dialogs == {22, *range(35, 68)}
    # 22 is the screen adjustment prompt in devmenuitems.
    assert dialogs - {22} <= ITEMS.keys()
    pytest.importorskip("PIL.ImageFont")
    advances = {lang: widths(lang) for lang in LANGS}
    for i, words in ITEMS.items():
        stream = word(0x3600E8 + i * 4)
        font = struct.unpack_from("<h", data, stream)[0]
        table = word(0x35C1B8 + font * 4)
        for lang, text in zip(LANGS, words, strict=True):
            codes = mapping(lang)
            for line in text.splitlines():
                width = 0
                for c in line:
                    code = codes[c]
                    if code < 0:
                        width -= code
                    else:
                        sprite = word(table + (code - 1) * 4)
                        original = struct.unpack_from("<H", data, sprite + 12)[0]
                        width += advances[lang].get(sprite + 12, original)
                # The menu uses 420 px between the two 110 px side margins.
                assert width <= 420, (i, lang, width)
    for i in (350, 351, 352, 353):
        native = struct.unpack_from("<92h", data, word(0x3600E8 + i * 4))
        assert native[0] == 4 and native[-1] == 0 and 0 not in native[1:-1]
