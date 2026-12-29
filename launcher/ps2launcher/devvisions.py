"""Translate Klonoa 2 PAL's native PSMT4 level cards in the disc-read stream.

The game still uploads, animates, fades and samples its own texture packets.
Only the four-bit pixel indices change. Both the GS palettes and the backing
disc files stay untouched.
"""

import math
import mmap
import os
import struct
from functools import lru_cache
from pathlib import Path

from .devworld import ITEMS
from .models import LauncherError

# Indexed by GameGbl.vision >> 8. Normal stages have a title and subtitle.
# Boss stages show the boss at start and the venue in the pause menu.
_STAGES = (1, 2, *range(4, 20))
_BOSSES = (21, 22, 23, 24, 26, 27)
_TITLES = {stage: ITEMS[0x056 + i] for i, stage in enumerate(_STAGES)}
_TITLES.update({stage: ITEMS[0x050 + i] for i, stage in enumerate(_BOSSES)})
# The boss menu shortens Mobile Tank Biskarsh to Tank Biskarsh. Its level
# card has room for the original epithet as well as the shared name.
_TITLES[0x17] = tuple(
    f"{epithet} {name[0].lower()}{name[1:]}" if name.startswith("Танк ") else name
    for epithet, name in zip(("Самоходный", "Самохідний", "Самаходны"), ITEMS[0x052])
)

_SUBTITLES = {
    1: ("Встреча", "Зустріч", "Сустрэча"),
    2: ("Священные земли", "Священні землі", "Святыя землі"),
    4: ("Свидание с Тат", "Побачення з Тат", "Спатканне з Тат"),
    5: ("Бурные пороги", "Бурхливі пороги", "Бурныя парогі"),
    6: ("В недрах города", "У надрах міста", "У нетрах горада"),
    7: ("Под перекрёстным огнём", "Під перехресним вогнем", "Пад крыжаваным агнём"),
    8: ("Опасность близко", "Небезпека близько", "Небяспека блізка"),
    9: ("Вперёд, в Мира-Миру", "Уперед, до Міра-Міри", "Наперад, у Міра-Міру"),
    10: ("Страна горных чудес", "Країна гірських див", "Краіна горных цудаў"),
    11: ("Лабиринт иллюзий", "Лабіринт ілюзій", "Лабірынт ілюзій"),
    12: ("Катастрофа", "Катастрофа", "Катастрофа"),
    13: ("Завеса тьмы", "Завіса темряви", "Заслона цемры"),
    14: ("За песками", "За пісками", "За пяскамі"),
    15: ("Обратный отсчёт", "Зворотний відлік", "Зваротны адлік"),
    16: ("Где видят сны закаты", "Де заходи сонця бачать сни", "Дзе заходы сонца бачаць сны"),
    17: ("Освобождение", "Визволення", "Вызваленне"),
    18: (
        "Клоноа и испытание вихрем",
        "Клоноа та випробування вихором",
        "Клоноа і выпрабаванне віхрам",
    ),
    19: (
        "Клоноа и испытание ураганом",
        "Клоноа та випробування ураганом",
        "Клоноа і выпрабаванне ўраганам",
    ),
}

_VENUES = {stage: ITEMS[0x069 + i] for i, stage in enumerate(_BOSSES)}

# (destination X, Y, width, height) in the preloaded TBP 0x2640 texture.
_WORDS = {
    (0, 344, 384, 56): ("banner", ("НАЧАЛО УРОВНЯ", "ПОЧАТОК РІВНЯ", "ПАЧАТАК УЗРОЎНЮ")),
    (0, 400, 384, 56): ("banner", ("УРОВЕНЬ ПРОЙДЕН!", "РІВЕНЬ ПРОЙДЕНО!", "УЗРОВЕНЬ ПРОЙДЗЕНЫ!")),
    (0, 456, 384, 56): ("banner", ("ПОВТОР УРОВНЯ", "ПОВТОР РІВНЯ", "ПАЎТОР УЗРОЎНЮ")),
    (0, 308, 172, 32): ("pause", ("ПАУЗА", "ПАУЗА", "ПАЎЗА")),
    (0, 288, 96, 20): ("timer", ("ВРЕМЯ", "ЧАС", "ЧАС")),
    (288, 196, 96, 20): ("timer", ("РЕКОРД", "РЕКОРД", "РЭКОРД")),
}


@lru_cache(maxsize=10)
def _font(names):
    from PIL import ImageFont

    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for name in names:
        try:
            return ImageFont.truetype(str(fonts / name), 126)
        except OSError:
            pass
    raise LauncherError("Нет шрифта с поддержкой кириллицы для названий уровней")


# Curved lettering for the large blue banners. Units are hundredths of the
# cap height. A pair marks a line end, two pairs a quadratic control and end.
# Separate contours after the first cut counters out of the solid silhouette.
_LETTERS = {
    "Н": (
        "0 0,33 0,24 17 27 37,51 37,54 15 45 0,79 0,65 73 83 100,46 100,54 77 51 56,27 56,27 91 37 100,1 100,10 23 0 0",
    ),
    "А": (
        "0 100,9 80 7 47,9 10 29 0,76 0,69 52 83 100,48 100,54 89 53 60,29 60,30 86 43 100",
        "29 42,31 13 50 16,56 21 54 42",
    ),
    "Ч": (
        "0 0,35 0,26 17 28 38,29 56 52 42,53 14 43 0,80 0,65 48 81 100,45 100,53 83 51 63,6 76 8 34,8 8 0 0",
    ),
    "Л": (
        "0 100,18 78 19 46,26 6 9 0,81 0,67 68 85 100,46 100,55 82 53 23,48 8 41 29,37 97 0 100",
    ),
    "О": (
        "22 0,61 0,113 59 44 100,36 100,-25 67 22 0",
        "28 15,59 24 56 61,55 72 46 79,16 56 28 15",
    ),
    "У": (
        "0 0,32 0,31 24 44 46,62 16 44 0,82 0,73 60 41 91,5 114 1 77,13 61 19 79,28 85 34 65,10 33 0 0",
    ),
    "Р": ("0 0,60 0,101 44 27 65,27 91 39 100,0 100,10 29 0 0", "26 12,62 21 26 52,22 26 26 12"),
    "В": (
        "0 0,57 0,88 18 58 45,91 75 55 100,0 100,15 61 0 0",
        "25 12,60 16 26 40",
        "26 53,66 82 26 85",
    ),
    "Е": (
        "23 0,74 0,69 25,21 17 25 29,27 39 61 35,71 58 49 58,21 51 24 59,44 89 76 68,78 105 35 99,-26 76 23 0",
    ),
    "Ь": ("0 0,37 0,25 9 25 35,101 53 60 100,0 100,12 86 0 0", "26 47,66 71 27 87,23 77 26 47"),
    "П": (
        "0 0,72 0,86 9 79 48,72 93 86 100,53 100,47 86 53 43,55 6 29 17,22 88 38 100,0 100,12 78 0 0",
    ),
    "И": (
        "0 0,36 0,23 13 25 69,42 49 54 0,83 0,68 77 87 100,48 100,56 97 55 37,39 95 19 100,0 100,12 61 0 0",
    ),
    "Д": (
        "0 79,19 78 20 48,24 5 15 0,81 0,71 61 84 80,92 80,86 115,66 99,23 99,5 115",
        "31 81,47 57 42 21,47 12 55 17,54 64 58 81",
    ),
    "!": ("12 69,-14 6 13 0,42 -1 12 69",),
    "Г": ("0 0,69 0,63 33,33 10 26 23,24 87 40 100,0 100,16 44 0 0",),
    "К": (
        "0 0,37 0,26 12 26 46,51 16 44 0,82 0,55 47 42 47,53 75 83 96,54 112 26 59,24 83 37 100,0 100,14 63 0 0",
    ),
    "З": (
        "0 0,57 0,88 17 51 44,83 55 68 83,50 109 13 96,-3 87 7 72,19 62 25 79,49 86 46 66,42 50 12 57,20 37,51 35 46 23,42 15 8 29",
    ),
    "Я": (
        "18 0,79 0,64 45 79 100,43 100,51 89 51 57,31 111 0 96,15 86 27 57,-15 32 18 0",
        "51 13,52 44,13 23 51 13",
    ),
    "Т": ("0 0,86 0,78 36,65 35 54 16,55 83 68 100,19 100,34 80 31 16,18 42 10 35",),
    "І": ("0 0,35 0,26 73 42 100,0 100,14 76 0 0",),
    "Ц": (
        "0 0,36 0,21 18 27 80,53 80,55 16 44 0,80 0,72 67 86 80,91 80,85 115,64 100,1 100,11 29 0 0",
    ),
    "Ж": (
        "0 0,36 0,29 25 52 45,50 19 42 0,81 0,73 19 71 45,94 25 87 0,123 0,105 39 86 47,98 79 126 95,102 113 71 56,71 81 83 100,40 100,51 81 52 56,21 113 -3 95,25 79 37 47,18 39 0 0",
    ),
}


@lru_cache(maxsize=32)
def _glyph(c):
    from PIL import Image, ImageDraw

    if c in "ЫЮ":
        first, second = ("Ь", "І") if c == "Ы" else ("І", "О")
        left, right = _glyph(first), _glyph(second)
        tile = Image.new("L", (left.width + right.width, 140))
        tile.paste(left)
        tile.paste(right, (left.width, 0))
        if c == "Ю":
            ImageDraw.Draw(tile).rectangle((20, 62, 55, 80), 255)
        return tile
    tile = Image.new("L", (150, 140))
    draw = ImageDraw.Draw(tile)
    base = {"Й": "И", "Ў": "У"}.get(c, c)
    for index, path in enumerate(_LETTERS[base]):
        pts = []
        for segment in path.split(","):
            coords = list(map(int, segment.split()))
            if len(coords) == 4:
                x, y = pts[-1]
                a, b, u, v = coords
                for n in range(1, 17):
                    t = n / 16
                    s = 1 - t
                    pts.append(
                        (
                            s * s * x + 2 * s * t * a + t * t * u,
                            s * s * y + 2 * s * t * b + t * t * v,
                        )
                    )
            else:
                pts.append(coords)
        draw.polygon([(x + 10, y + 23) for x, y in pts], 255 if index == 0 else 0)
    if c != base:
        draw.arc((31, -6, 73, 17), 0, 180, 255, 11)
    if c == "!":
        draw.ellipse((9, 98, 36, 123), 255)
    left, _, right, _ = tile.getbbox()
    return tile.crop((left, 0, right, tile.height))


def _banner_word(text):
    from PIL import Image

    tiles = [_glyph(c) for c in text]
    mask = Image.new("L", (sum(tile.width + 5 for tile in tiles), 140))
    x = 0
    for tile in tiles:
        mask.paste(tile, (x, 0))
        x += tile.width + 5
    return mask.crop(mask.getbbox())


def _banner(text):
    from PIL import Image

    # The PS2 animates the two words separately. Keep the seam clear even
    # for long Belarusian phrases. Preserve a little room above for Й/Ў.
    if " " not in text:
        return _banner_word(text)
    if text in _WORDS[(0, 456, 384, 56)][1]:
        bounds = (24, 169, 185, 362)
    elif text in _OVER[(0, 70, 384, 56)][1]:
        bounds = (53, 192, 209, 335)
    else:
        bounds = (32, 177, 197, 353)
    mask = Image.new("L", (768, 112))
    for word, left, right in zip(text.split(), bounds[::2], bounds[1::2]):
        part = _banner_word(word)
        top = 9 if "Й" in word or "Ў" in word else 15
        # Leave one fully transparent row below the descenders and white rim.
        bottom = 53 if "Д" in word or "Ц" in word else 52
        mask.paste(
            part.resize(((right - left) * 2, (bottom - top) * 2), Image.Resampling.LANCZOS),
            (left * 2, top * 2),
        )
    return mask


@lru_cache(maxsize=1024)
def _ink(char, face, style, tilt):
    """Render a glyph at its native baseline before resizing the whole line."""
    from PIL import Image, ImageDraw

    weight = {"timer": 6, "night": 2}.get(style, 0)
    left, top, right, bottom = face.getbbox(char, anchor="ls", stroke_width=weight)
    pad = 16
    glyph = Image.new("L", (right - left + 2 * pad, bottom - top + 2 * pad))
    draw = ImageDraw.Draw(glyph)
    draw.text((pad - left, pad - top), char, 255, anchor="ls", font=face, stroke_width=weight)
    # Restore the uneven angles of the painted letters. Shear around the
    # centre rather than the baseline, so adjacent capitals stay separated.
    roll = 0.6 * (tilt - 0.06)
    glyph = glyph.transform(
        glyph.size,
        Image.Transform.AFFINE,
        (1, tilt, -glyph.height * tilt / 2, -roll, 1, roll * glyph.width / 2),
        Image.Resampling.BICUBIC,
    )
    bounds = glyph.getbbox()
    if not bounds:
        raise LauncherError(f"Нет глифа для {char!r} в титрах Klonoa 2 PAL")
    glyph = glyph.crop(bounds)
    base = top - pad + bounds[1]
    if style == "sub" and char.islower():
        glyph = glyph.resize((glyph.width, round(glyph.height * 0.85)), Image.Resampling.LANCZOS)
        base = round(base * 0.85)
    return glyph, base


def _line(text, style, face):
    from PIL import Image, ImageDraw

    angle = {
        "title": (0.14, 0.10, 0.16, 0.06, 0.09, -0.04),
        "venue": (0.13, 0.06, 0.11, 0.04, 0.08, -0.01),
        "sub": (0.05, 0.01, 0.04, 0, 0.06, -0.03),
        "timer": (0.01, 0.08, -0.06, 0.04),
        "pause": (-0.08, 0.04, -0.01, 0.03, -0.04),
        "night": (0.04, 0.03, -0.01, 0.04),
    }[style]
    gap = {"sub": 10, "venue": 5, "title": 5, "night": 2, "timer": 5, "pause": 7}[style]
    mask = Image.new("L", (180 * len(text), 210))
    x = 0
    for i, c in enumerate(text):
        if c == " ":
            x += 36
            continue
        if c == "~":
            pts = [(x + j, 100 - round(10 * math.sin(math.tau * j / 80 - 0.6))) for j in range(89)]
            ImageDraw.Draw(mask).line(pts, 255, 18, joint="curve")
            x += 102
            continue
        glyph, offset = _ink(c, face, style, angle[i % len(angle)])
        mask.paste(glyph, (x, 145 + offset))
        x += glyph.width + gap
    return mask


def _mask(text, style, width, height):
    from PIL import Image, ImageFilter

    fonts, line_height, max_width, aspect, top, border = {
        "banner": ((), 38, 336, 0.92, 15, 2),
        "title": (("timesbd.ttf", "georgiab.ttf"), 29, 348, 0.76, 11, 1.5),
        "venue": (("timesbd.ttf", "georgiab.ttf"), 21, 246, 0.76, 9, 1),
        "sub": (("comic.ttf", "trebuc.ttf"), 21, 343, 0.76, 10, 1),
        "pause": (("arialbd.ttf", "trebucbd.ttf"), 25, 126, 1.0, 3, 1),
        "night": (("georgiab.ttf", "timesbd.ttf"), 42, 342, 0.68, 15, 2),
        "timer": (("arialbd.ttf", "trebucbd.ttf"), 15, 58, 0.85, 2, 1),
    }[style]
    if style == "banner":
        mask = _banner(text)
        cap = 100
    else:
        face = _font(fonts)
        cap = face.getbbox("Н")[3] - face.getbbox("Н")[1]
        mask = _line(text, style, face)
    if style == "banner" and " " in text:
        fine = mask
    else:
        mask = mask.crop(mask.getbbox())
        h = min(height - top - math.ceil(border) - 1, round(mask.height * line_height / cap))
        w = min(max_width, round(mask.width * line_height / cap * aspect))
        x = width - w - 2 if style == "timer" else (width - w) // 2
        fine = Image.new("L", (width * 2, height * 2))
        fine.paste(mask.resize((w * 2, h * 2), Image.Resampling.LANCZOS), (2 * x, 2 * top))
    rim = fine.filter(ImageFilter.MaxFilter(1 + 2 * int(2 * border)))
    return tuple(m.resize((width, height), Image.Resampling.BOX).tobytes() for m in (fine, rim))


def _ramp(source, width, colors):
    """Sample each original band, excluding white or navy borders and highlights."""
    blues = {i for i, (r, g, b, a) in enumerate(colors) if r < 24 and b > 210 and a > 240}
    stride = width // 2
    bands = {}
    for row in range(len(source) // stride):
        counts = [0] * 16
        for pair in source[row * stride : (row + 1) * stride]:
            counts[pair & 15] += 1
            counts[pair >> 4] += 1
        sample = max(blues, key=counts.__getitem__, default=None)
        if sample is not None and counts[sample] >= 5:
            bands[row] = colors[sample][:3]
    if not bands:
        raise LauncherError("Не удалось прочитать градиент надписи Klonoa 2 PAL")
    # Accents and descending strokes can extend beyond the English capitals.
    return [bands[min(bands, key=lambda y: abs(y - row))] for row in range(len(source) // stride)]


@lru_cache(maxsize=384)
def _pixels(style, text, width, height, clut, source):
    inner, outer = _mask(text, style, width, height)
    colors = [(r, g, b, min(255, a * 2)) for r, g, b, a in struct.iter_unpack("4B", clut)]

    def nearest(r, g, b, a):
        return min(
            range(16),
            key=lambda i: (
                (colors[i][0] - r) ** 2
                + (colors[i][1] - g) ** 2
                + (colors[i][2] - b) ** 2
                + 3 * (colors[i][3] - a) ** 2
            ),
        )

    white = (254, 254, 254)
    edge = {
        "banner": white,
        "sub": (23, 101, 255),
        "title": (20, 98, 251),
        "venue": (0, 63, 187),
        "pause": (2, 74, 89),
        "night": (0, 33, 134),
        "timer": (0, 0, 0),
    }[style]
    ramp = _ramp(source, width, colors) if source else None
    fill = (82, 209, 254) if style == "venue" else white
    lookup = {}
    raw = bytearray(width * height)
    for pos, coverage in enumerate(outer):
        if coverage < 16:
            continue
        row = pos // width
        if ramp:
            fill = ramp[row]
        if style == "title":
            # Grey one-pixel bevel on the lower right of white faces.
            fill = (166, 167, 168) if inner[pos] >= 100 and inner[pos + width + 1] < 100 else white
        key = (fill, inner[pos] >> 4, coverage >> 4)
        value = lookup.get(key)
        if value is None:
            factor = min(1, inner[pos] / coverage)
            rgb = [round(a + (b - a) * factor) for a, b in zip(edge, fill)]
            value = lookup[key] = nearest(*rgb, coverage)
        raw[pos] = value
    return bytes(a | (b << 4) for a, b in zip(raw[::2], raw[1::2]))


_OVER = {
    (0, 0, 384, 70): ("night", ("Доброй ночи!", "На добраніч!", "Дабранач!")),
    (0, 70, 384, 56): ("banner", ("КОНЕЦ ИГРЫ", "КІНЕЦЬ ГРИ", "КАНЕЦ ГУЛЬНІ")),
}
_LOADING = {
    (0, 0, 384, 56): ("banner", ("ЗАГРУЗКА", "ЗАВАНТАЖЕННЯ", "ЗАГРУЗКА")),
}


def _u32(data, pos):
    return struct.unpack_from("<I", data, pos)[0]


def _child(data, parent, index):
    if index >= _u32(data, parent):
        raise LauncherError("Неверный индекс в архиве титров Klonoa 2 PAL")
    return parent + _u32(data, parent + 4 + 4 * index)


def _translations(stage):
    entries = dict(_WORDS)
    entries[(0, 0, 360, 56)] = ("title", _TITLES[stage])
    entries[(0, 104, 256, 40)] = ("venue", _VENUES.get(stage, _TITLES[stage]))
    if stage in _SUBTITLES:
        entries[(0, 56, 360, 44)] = ("sub", tuple(f"~ {text} ~" for text in _SUBTITLES[stage]))
    if stage < 18:
        entries = {rect: label for rect, label in entries.items() if label[0] != "timer"}
    return entries


def _textures(data, start, bank, entries, lang):
    # GMS DMA chain, each BITBLTBUF/TRXPOS/TRXREG/TRXDIR + IMAGE is 6 qwords.
    # A PSMT4 image is followed by a separate 8x2 PSMCT32 palette transfer.
    pos = start + 16
    end = pos + 16 * (_u32(data, start) & 65535)
    seen = set()
    while pos + 96 <= end and _u32(data, pos + 24) == 0x50:
        tb = _u32(data, pos + 20)
        x, y = struct.unpack_from("<HH", data, pos + 36)
        width, height = struct.unpack_from("<II", data, pos + 48)
        rect = (x, y, width, height)
        size = 16 * (_u32(data, pos + 80) & 0x7FFF)
        pos += 96
        if tb >> 24 == 20 and tb & 0x3FFF == bank and rect in entries:
            pal = pos + size + 96
            if (
                size * 2 != width * height
                or pal + 64 > end
                or _u32(data, pal - 76) >> 24 != 0
                or struct.unpack_from("<II", data, pal - 48) != (8, 2)
                or rect in seen
            ):
                raise LauncherError(f"Неожиданный формат текстуры Klonoa 2 PAL 0x{pos:X}")
            seen.add(rect)
            style, labels = entries[rect]
            source = data[pos : pos + size] if style in {"banner", "night", "pause"} else None
            yield pos, _pixels(style, labels[lang], width, height, data[pal : pal + 64], source)
        pos += size
    if seen != entries.keys():
        raise LauncherError(f"Неполный набор титров Klonoa 2 PAL 0x{start:X}")


def patches(root: Path, lang: str):
    """Yield KLDATA1 byte offsets and PSMT4 payloads, in disc order."""
    if lang not in ("ru", "uk", "be"):
        return
    language = ("ru", "uk", "be").index(lang)
    disc = root if (root / "KLDATA1.BIN").is_file() else root / "PAL" / "disc"
    head = (disc / "HEADPACK.BIN").read_bytes()
    table = _child(head, _child(head, 0, 0), 0)
    if _u32(head, table) != 200:
        raise LauncherError("Ожидается HEADPACK от Klonoa 2 PAL")
    with (
        (disc / "KLDATA1.BIN").open("rb") as file,
        mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data,
    ):

        def gms(archive, group, index):
            offset = _u32(head, table + 4 + 8 * archive) * 2048
            return _child(data, _child(data, offset, group), index)

        for stage in _TITLES:
            yield from _textures(data, gms(stage * 2, 0, 0), 0x2640, _translations(stage), language)
        yield from _textures(data, gms(64, 7, 0), 0x2640, _OVER, language)
        yield from _textures(data, gms(199, 0, 1), 0x3E00, _LOADING, language)
