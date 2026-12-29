"""Cyrillic characters in the PAL menu's own 4-bit GS font atlases."""

import string
import zlib
from functools import lru_cache
from pathlib import Path

from .models import LauncherError

ALPHABETS = {
    "ru": "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ",
    "uk": "АБВГҐДЕЄЖЗИІЇЙКЛМНОПРСТУФХЦЧШЩЬЮЯ",
    "be": "АБВГДЕЁЖЗІЙКЛМНОПРСТУЎФХЦЧШЫЬЭЮЯ",
}

# Keep original shared forms, advances, digits and Latin file names.
_SHARED = dict(zip("АВЕКМНОРСТХаеорсухІі", "ABEKMHOPCTXaeopcyxIi", strict=True))
_LATIN = string.ascii_uppercase + string.ascii_lowercase + "0123456789!?,.-=:\"'()<>/@♪…&“·;¡"
# Names are stored as glyph indices, shared by every language. Reserve
# seven keyboard punctuation cells and the last unused glyph for ҐЄЇЎ.
# Retain the music-note slot, slash and punctuation used by the game.
_SLOTS = {
    char: slot
    for slot, char in enumerate(
        (c for c in ALPHABETS["ru"] + ALPHABETS["ru"].lower() if c not in _SHARED), 85
    )
}

_SLOTS.update(dict(zip("ҐґЄєЇїЎў", (77, 79, 80, 81, 82, 83, 84, 133), strict=True)))


def mapping(lang):
    """Return one-based SYMBOL IDs. Negative values encode spacing in menu strings."""
    if lang not in ALPHABETS:
        raise ValueError(lang)
    symbols = {char: i for i, char in enumerate(_LATIN, 1) if i not in _SLOTS.values()}
    symbols.update({" ": -5, "—": 67, "–": 67, "«": 70, "»": 70, "’": 71, "”": 70})
    symbols.update({letter: symbols[latin] for letter, latin in _SHARED.items()})
    symbols.update(_SLOTS)
    return symbols


# PAL KLDATA1 offsets. Each tuple describes an IMAGE stream (PSMT4, linear
# upload), the companion 16-colour CLUT and the unmodified payload checksum.
_ATLAS = {
    2: (300, 184, 14, 22, 21, 0xCCCCC991),
    3: (512, 144, 20, 24, 25, 0x1C503273),
    4: (512, 144, 20, 24, 25, 0x9A151640),
    5: (768, 432, 48, 48, 16, 0x444C26B5),
}
_BANKS = (
    (2, 0x1395EA90, 0x139656C0),
    (3, 0x139551F0, 0x1395E250),
    (4, 0x1396A320, 0x13973380),
    (4, 0x13973460, 0x1397C4C0),
    (3, 0x1397C560, 0x139855C0),
    *((5, 0x10B6F2E0 + i * 0x2D240, 0x10B97B40 + i * 0x2D240) for i in range(5)),
)


@lru_cache(maxsize=2)
def _face(serif):
    from PIL import ImageFont

    candidates = (
        ("timesbd.ttf", "georgiab.ttf", "DejaVuSerif-Bold.ttf")
        if serif
        else ("ARIALNB.TTF", "arialbd.ttf", "DejaVuSans-Bold.ttf")
    )
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, 128)
        except OSError:
            pass
    raise LauncherError("Не найден шрифт с кириллицей для меню PAL.")


@lru_cache(maxsize=512)
def _glyph(bank, char):
    from PIL import Image, ImageDraw

    _, _, cw, ch, _, _ = _ATLAS[bank]
    # Match the original upper-case height, baseline and side bearings of
    # each PAL SYMBOL sheet. The file-name display has its own serif face.
    caps, baseline, relative_width = {
        2: (12, 18, 0.81),
        3: (14, 19, 0.89),
        4: (14, 19, 0.89),
        5: (32, 39, 0.64),
    }[bank]
    face = _face(bank == 5)
    cap = -face.getbbox("H", anchor="ls")[1]
    advance = face.getlength(char)
    ratio = caps / cap
    width = min(cw, max(4, round(advance * ratio * relative_width)))
    # Render at high resolution to retain the dots and short accents in
    # Ё, Й, Ї, Ў. Fit each outline inside its own GS cell before quantization.
    mask = Image.new("L", (256, 256))
    ImageDraw.Draw(mask).text((32, 160), char, font=face, anchor="ls", fill=255)
    left, top, right, bottom = mask.getbbox()
    y = max(0, baseline + round((top - 160) * ratio))
    bottom_y = min(ch, baseline + round((bottom - 160) * ratio))
    ink_width = max(2, min(width - 1, round((right - left) * ratio * relative_width)))
    ink = mask.crop((left, top, right, bottom)).resize(
        (ink_width, bottom_y - y), Image.Resampling.LANCZOS
    )
    cell = Image.new("L", (cw, ch))
    x = (cw - ink_width + 1) // 2 if bank in (4, 5) else (width - ink_width - 1) // 2
    cell.paste(ink, (x, y))
    return width, cell.tobytes()


def _new_letters(lang):
    return [(g, c) for c, g in mapping(lang).items() if c in _SLOTS]


def widths(lang):
    """Return PAL EE addresses of uint16_t advances for proportional fonts."""
    updates = {}
    for bank, first in ((2, 0x358348), (3, 0x358DB0), (3, 0x35ACE8)):
        for g, char in _new_letters(lang):
            updates[first + (g - 1) * 16 + 12] = _glyph(bank, char)[0]
    return updates


def _patched(data, bank, palette, letters):
    w, h, cw, ch, columns, crc = _ATLAS[bank]
    if len(data) != w * h // 2 or zlib.crc32(data) != crc or len(palette) != 64:
        raise LauncherError(f"Данные шрифта PAL {bank} не совпадают с исходным диском.")
    # CLUT entries are not sorted. Only replace indices, keeping original
    # colour modulation, blending and all untouched Latin/menu symbols.
    alpha = [min(255, v * 2) for v in palette[3::4]]
    indices = bytes(min(range(16), key=lambda i: abs(a - alpha[i])) for a in range(256))
    out = bytearray(data)
    for g, char in letters:
        x = (g - 1) % columns * cw
        y = (g - 1) // columns * ch
        pixels = _glyph(bank, char)[1].translate(indices)
        for row in range(ch):
            pos = ((row + y) * w + x) // 2
            start = row * cw
            out[pos : pos + cw // 2] = bytes(
                pixels[i] | pixels[i + 1] << 4 for i in range(start, start + cw, 2)
            )
    return bytes(out)


def patches(root: Path, lang: str):
    """Yield KLDATA1.BIN patches. Never open the source game for writing."""
    if lang not in ALPHABETS:
        return
    path = Path(root)
    if path.is_dir():
        path = next(
            (p for p in (path / "KLDATA1.BIN", path / "PAL/disc/KLDATA1.BIN") if p.is_file()), None
        )
    if path is None or not path.is_file():
        raise LauncherError("Не найден KLDATA1.BIN с исходными шрифтами PAL.")
    letters = _new_letters(lang)
    cache = {}
    with path.open("rb") as file:
        for bank, offset, clut in sorted(_BANKS, key=lambda x: x[1]):
            w, h, *_ = _ATLAS[bank]
            file.seek(offset)
            data = file.read(w * h // 2)
            file.seek(clut)
            palette = file.read(64)
            key = bank, palette
            if key not in cache:
                cache[key] = _patched(data, bank, palette, letters)
            elif zlib.crc32(data) != _ATLAS[bank][-1]:
                raise LauncherError(f"Не совпадает копия шрифта PAL {bank}.")
            yield offset, cache[key]
