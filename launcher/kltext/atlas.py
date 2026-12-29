"""Compile original Cyrillic glyphs for the PAL 4-bit GS font upload."""

import json
import zlib
from math import ceil
from pathlib import Path
from unicodedata import normalize

from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPainterPath, QTransform

from .collect import page_key, pages

NAMES = (
    (
        "Клоноа",
        "Лоло",
        "Попка",
        "Леорина",
        "Тат",
        "???",
        "Багуджи",
        "Верх. жрица",
        "Мометт",
        "Король",
        "Голос сна",
        "Монстр",
        "Жрица",
        "Старое древо",
        "Монстр",
        "Дворецкий",
        "Китон",
        "Лео",
        "Гроб",
        "Мира-мирка",
    ),
    (
        "Клоноа",
        "Лоло",
        "Попка",
        "Леоріна",
        "Тат",
        "???",
        "Багуджі",
        "Верх. жриця",
        "Мометт",
        "Король",
        "Голос сну",
        "Монстр",
        "Жриця",
        "Старе дерево",
        "Монстр",
        "Дворецький",
        "Кітон",
        "Лео",
        "Труна",
        "Міра-мірка",
    ),
    (
        "Клоноа",
        "Лоло",
        "Попка",
        "Леарына",
        "Тат",
        "???",
        "Багуджы",
        "Вярх. жрыца",
        "Момет",
        "Кароль",
        "Голас сну",
        "Пачвара",
        "Жрыца",
        "Старое дрэва",
        "Пачвара",
        "Дварэцкі",
        "Кітон",
        "Леа",
        "Труна",
        "Міра-мірка",
    ),
)

# Original PAL speaker cells, read left to right, six 80x24 labels per row.
# Cell 14 repeats Monster but is unused in the PAL script.
SOURCE_NAMES = (
    "Klonoa",
    "Lolo",
    "Popka",
    "Leorina",
    "Tat",
    "???",
    "Baguji",
    "H. Priestess",
    "Momett",
    "King",
    "Dream Voice",
    "Monster",
    "Priestess",
    "Old Tree",
    "Monster",
    "Butler",
    "Kiton",
    "Leo",
    "Coffin",
    "Mira-Miran",  # addressed as "ma'am" on page 0182
)

# The game retains its own Latin rows at v=96..191. Reuse those cells for
# identical Cyrillic letters, including Ukrainian/Belarusian І і. Widths
# come from the PAL advance table, with a tighter stop for repeated dots.
LATIN = """ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789!?,.-=:"'()"""
WIDTHS = (
    12,
    10,
    12,
    13,
    9,
    9,
    13,
    13,
    5,
    7,
    11,
    8,
    15,
    13,
    14,
    10,
    14,
    11,
    10,
    10,
    12,
    13,
    18,
    12,
    11,
    12,
    9,
    10,
    9,
    11,
    9,
    8,
    10,
    9,
    5,
    7,
    9,
    5,
    14,
    9,
    10,
    10,
    10,
    7,
    8,
    7,
    10,
    10,
    14,
    10,
    10,
    10,
    10,
    6,
    10,
    10,
    10,
    10,
    10,
    10,
    10,
    10,
    6,
    7,
    6,
    5,
    7,
    11,
    5,
    7,
    6,
    7,
    7,
)
ORIGINAL = {
    token: (i % 25 * 20, 96 + i // 25 * 24, width)
    for i, (token, width) in enumerate(zip(LATIN, WIDTHS, strict=True))
}
for ru, en in zip("АВЕКМНОРСТХІаеорсухі", "ABEKMHOPCTXIaeopcyxi", strict=True):
    ORIGINAL[ru] = ORIGINAL[en]

GLYPHS = "".join(
    c
    for c in "".join(chr(c) for c in range(0x410, 0x450)) + "ЁёЄєІіЇїҐґЎў/«»—–’…;„“”‘№+*%&[]"
    if c not in ORIGINAL
)
BASE = Path(__file__).parent
LOOKUP = [
    min(
        range(16),
        key=lambda j: abs(
            a / 255 * 128 - (0, 11, 31, 34, 42, 50, 58, 72, 90, 91, 103, 114, 117, 127, 128, 128)[j]
        ),
    )
    for a in range(256)
]


def render(names, glyphs=GLYPHS):
    assert len(glyphs) <= 126 and len(glyphs) == len(set(glyphs))
    assert len(names) == len(SOURCE_NAMES)
    image = QImage(512, 336, QImage.Format.Format_Alpha8)
    image.fill(0)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    data = {}
    font = QFont("Candara")
    font.setPixelSize(100)
    font.setWeight(QFont.Weight.Bold)
    for i, token in enumerate([*names, *glyphs]):
        caption = i < len(names)
        path = QPainterPath()
        path.addText(0, 0, font, token)
        # Reproduce the original 14 px capitals, 10 px x-height, slight
        # forward lean and baseline. Keep diacritics inside the 24 px cell.
        bounds = path.boundingRect()
        sy = min(0.221, 17.9 / max(1, -bounds.top()), 5.3 / max(1, bounds.bottom()))
        shape = QTransform(0.18 if caption else 0.19, 0, -0.055 * sy, sy, 0, 0).map(path)
        box = shape.boundingRect()
        size = 80 if caption else 24
        scale = min(1.0, (size - 2) / box.width())
        width = min(size, ceil(box.width() * scale + 0.5) + 1)
        x = i % 6 * 80 if caption else (i - len(names)) % 21 * 24
        y = i // 6 * 24 if caption else 192 + (i - len(names)) // 21 * 24
        if not caption:
            data[token] = (x, y, width)
        p.save()
        p.setClipRect(x, y, size, 24)
        origin = size - 1 - box.width() * scale if caption else 0.5
        p.translate(x + origin, y + 18.3)
        p.scale(scale, 1)
        p.translate(-box.left(), 0.0)
        p.fillPath(shape, QColor("white"))
        p.restore()
    p.end()
    pixels = image.constBits().tobytes()
    # The three most opaque GS palette entries are a vertical gradient.
    output = bytearray()
    for y in range(336):
        ink = 15 if y % 24 < 9 else 14 if y % 24 < 12 else 13
        ramp = bytes(ink if v >= 13 else v for v in LOOKUP)
        row = pixels[y * 512 : (y + 1) * 512].translate(ramp)
        output.extend(a | b << 4 for a, b in zip(row[::2], row[1::2]))
    for x, y, width in data.values():
        assert any(
            pixels[row * 512 + x : row * 512 + x + width].strip(b"\x00") for row in range(y, y + 24)
        )
    data.update(ORIGINAL)
    data["ʼ"] = data["’"]
    data["‑"] = data["-"]
    return output, data


def speakers(words):
    i = 0
    out = []
    while i < len(words):
        code = words[i]
        i += 1
        if code == -4:
            if not 0 <= words[i] < len(SOURCE_NAMES) or words[i + 1] != 68:
                raise ValueError("Unexpected speaker or missing colon in the PAL script")
            out.append([words[i], 1])
        elif code >= 0:
            out[-1][1] += 1
        if code in (-4, -7, -8, -11, -12, -13, -16):
            i += 1
    return out


if __name__ == "__main__":
    from ps2launcher.devdialogue import catalogue

    app = QGuiApplication([])
    # Keep a complete alphabet while accommodating new punctuation from all
    # translation parts, even if an earlier revision did not use a character.
    used = {
        c
        for _, lines in catalogue().values()
        for text in lines
        for c in normalize("NFC", text)
        if not c.isspace()
    }
    extra = used.difference(GLYPHS, ORIGINAL, "ʼ‑")
    glyphs = GLYPHS + "".join(sorted(extra))
    if len(glyphs) > 126:
        raise ValueError(f"Too many new PAL glyphs: {sorted(extra)}")
    out = bytearray()
    for names in NAMES:
        buf, table = render(names, glyphs)
        out += buf
    groups = {f"{page_key(w):016x}": speakers(w) for _, w, _ in pages()}
    (BASE / "font4.bin").write_bytes(zlib.compress(out, 9))
    (BASE / "font4.json").write_text(json.dumps((table, groups), ensure_ascii=False), "utf8")
