"""Read the PAL Kazuya FHM/GMS texture banks and emit private text patches."""

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont


def _read(file, pos, size):
    file.seek(pos)
    data = file.read(size)
    if len(data) != size:
        raise ValueError(f"Truncated KLDATA bank at {pos:#x}")
    return data


def _fhm(file, pos, limit):
    count = int.from_bytes(_read(file, pos, 4), "little")
    if count > 512:
        raise ValueError(f"Expected FHM directory at {pos:#x}")
    fields = struct.unpack(f"<{count}I", _read(file, pos + 4, count * 4))
    addrs = [pos + field for field in fields] + [limit]
    if sorted(addrs) != addrs or addrs[0] < pos + (count + 1) * 4:
        raise ValueError(f"Invalid FHM directory at {pos:#x}")
    return list(zip(addrs, addrs[1:]))


@dataclass(frozen=True)
class Slot:
    offset: int
    clut: int
    width: int
    height: int
    x: int
    y: int
    tbp: int
    cbp: int
    bits: int

    def palette(self, file):
        data = _read(file, self.clut, 4 << self.bits)
        colors = [(r, g, b, min(a * 2, 255)) for r, g, b, a in struct.iter_unpack("4B", data)]
        if self.bits == 8:
            # GS CSM1 non-linear palette order.
            colors = [colors[(i & ~24) | ((i & 8) << 1) | ((i & 16) >> 1)] for i in range(256)]
        return colors

    def indices(self, file):
        data = _read(file, self.offset, self.width * self.height * self.bits // 8)
        if self.bits == 4:
            data = bytes(n for byte in data for n in (byte & 15, byte >> 4))
        return Image.frombytes("L", (self.width, self.height), data)

    def read(self, file):
        img = self.indices(file)
        img.putpalette(bytes(c for rgba in self.palette(file) for c in rgba), "RGBA")
        return img.convert("RGBA")


def parse(file, start, end):
    """Decode consecutive GIF transfers, each followed by its CLUT."""
    cursor = start + 16
    texture = None
    while cursor + 96 <= end:
        item = struct.unpack("<24I", _read(file, cursor, 96))
        if item[6:19:4] != (0x50, 0x51, 0x52, 0x53):
            break
        addr = cursor + 96
        cursor = addr + (item[20] & 0x7FFF) * 16
        if cursor > end or cursor == addr:
            raise ValueError(f"Invalid GMS transfer length at {addr:#x}")
        mode, base = (item[5] >> 24) & 63, item[5] & 16383
        if mode in (19, 20):
            bits = 8 if mode == 19 else 4
            width, height = item[12] & 4095, item[13] & 4095
            if width * height * bits > (cursor - addr) * 8:
                raise ValueError(f"Image exceeds packet at {addr:#x}")
            texture = dict(
                offset=addr,
                width=width,
                height=height,
                x=item[9] & 2047,
                y=(item[9] >> 16) & 2047,
                tbp=base,
                bits=bits,
            )
        elif mode == 0 and texture and cursor - addr == (4 << texture["bits"]):
            yield Slot(**texture, clut=addr, cbp=base)
            texture = None


def system(disc, archive=199, section=7):
    """English bank, indexed by (GMS number, zero-based texture ID)."""
    disc = Path(disc)
    head = (disc / "HEADPACK.BIN").read_bytes()
    table = struct.unpack_from("<I", head, 4)[0]
    table += struct.unpack_from("<I", head, table + 4)[0]
    if not 0 <= archive < struct.unpack_from("<I", head, table)[0]:
        raise ValueError(f"Invalid game archive {archive}")
    start, size = struct.unpack_from("<II", head, table + 4 + archive * 8)
    with (disc / "KLDATA1.BIN").open("rb") as file:
        folders = _fhm(file, start * 2048, (start + size) * 2048)
        return {
            (bank, slot): tex
            for bank, bounds in enumerate(_fhm(file, *folders[section]))
            for slot, tex in enumerate(parse(file, *bounds))
        }


_TEXT = {
    "ru": (
        "Доброе утро",
        "НАЖМИТЕ",
        "Завеса Лунатеи",
        "ВЫБОР УРОВНЯ",
        "РАЗРАБОТКА",
        "ВСЕ ПРАВА ЗАЩИЩЕНЫ",
    ),
    "uk": (
        "Доброго ранку",
        "НАТИСНІТЬ",
        "Завіса Лунатеї",
        "ВИБІР РІВНЯ",
        "РОЗРОБКА",
        "УСІ ПРАВА ЗАХИЩЕНО",
    ),
    "be": (
        "Добрай раніцы",
        "НАЦІСНІЦЕ",
        "Заслона Лунатэі",
        "ВЫБАР УЗРОЎНЮ",
        "РАСПРАЦОЎКА",
        "УСЕ ПРАВЫ АБАРОНЕНЫ",
    ),
}


def _type(text, size, font="trebucbd.ttf", tracking=0, inset=0):
    """Rasterize directly at the dimensions used by each original sprite."""
    for path in (font, "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            face = ImageFont.truetype(path, 96)
            break
        except OSError:
            continue
    else:
        raise OSError("Не найден шрифт с кириллицей для текста меню.")
    layer = Image.new("L", (int(face.getlength(text)) + (tracking + 10) * len(text) + 32, 180))
    draw = ImageDraw.Draw(layer)
    if tracking:
        pos = 12.0
        for ch in text:
            draw.text((pos, 12), ch, font=face, fill=255)
            pos += face.getlength(ch) + tracking
    else:
        draw.text((12, 12), text, font=face, fill=255)
    if inset:
        layer = layer.filter(ImageFilter.MinFilter(2 * inset + 1))
    return layer.crop(layer.getbbox()).resize(size, Image.Resampling.LANCZOS)


def _pack(indices):
    return bytes(a | (b << 4) for a, b in zip(indices[::2], indices[1::2]))


def _alpha_ramp(palette):
    indices = [i for i, rgba in enumerate(palette) if min(rgba[:3]) >= 254]
    if not indices:
        indices = list(range(len(palette)))
    return [min(indices, key=lambda i: abs(palette[i][3] - alpha)) for alpha in range(256)]


def _alpha_text(file, slot, text, box, font="trebucbd.ttf", tracking=0, *, bounds=None):
    """Replace just the translated columns, retaining shared lettering verbatim."""
    x, y, width, height = box
    left, right = bounds or (0, slot.width)
    mask = Image.new("L", (right - left, slot.height))
    mask.paste(_type(text, (width, height), font, tracking), (x - left, y))
    indices = slot.indices(file)
    indices.paste(mask.point(_alpha_ramp(slot.palette(file))), (left, 0))
    return indices.tobytes()


def _stamp(file, slot, text):
    # At five scanlines a reduced desktop font loses the counters and the
    # dots on Ї. Each octal digit is one three-pixel row, top to bottom.
    rows = {
        "З": "61216",
        "А": "25755",
        "В": "65656",
        "Е": "74647",
        "С": "34443",
        "Л": "35555",
        "У": "55224",
        "Н": "55755",
        "Т": "72222",
        "И": "55775",
        "І": "22222",
        "Ї": "50222",
        "О": "75557",
        "Э": "61316",
    }
    mask = Image.new("L", (4 * len(text), 5))
    x = 0
    for ch in text.upper():
        if ch == " ":
            x += 2
            continue
        for y, row in enumerate(rows[ch]):
            for dx in range(3):
                if int(row) & (4 >> dx):
                    mask.putpixel((x + dx, y), 230)
        x += 4
    mask = mask.crop(mask.getbbox()).resize((46, 5), Image.Resampling.LANCZOS)
    line = Image.new("L", (48, 6))
    line.paste(mask, (1, 1))
    return slot.offset + 9 * 24, _pack(line.point(_alpha_ramp(slot.palette(file))).tobytes())


def _subtitle(file, slot, text):
    # Keep the surrounding wordmark and its shadow intact. A cream bevel
    # and a dark brown outline use the original 256-colour indexed palette.
    width = slot.width
    fill = Image.new("L", (width, 34))
    fill.paste(_type(text, (434, 28), tracking=42), (63, 3))
    # Soften the corners before dilating, as on the original rounded letters.
    fill = fill.filter(ImageFilter.GaussianBlur(0.48))
    stroke = fill.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(0.6))
    edge = fill.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(0.48))
    palette = slot.palette(file)
    offset = slot.offset + width * 189
    used = set(_read(file, offset, width * 34))
    # The original CLUT has a ramp from transparent to brown and another
    # through gold to ivory. Restrict both to colours from the subtitle.
    outside = [i for i in used if palette[i][0] <= 91]
    inside = [i for i in used if palette[i][3] >= 254 and palette[i][0] >= 91]
    coverage = [min(outside, key=lambda i: abs(palette[i][3] - a)) for a in range(256)]
    bevel = [
        min(inside, key=lambda i: abs(palette[i][1] - (54 + k * 200 / 255))) for k in range(256)
    ]
    data = bytes(
        coverage[s] if s < 246 else bevel[min(255, (f * 5 + e) // 5)]
        for s, e, f in zip(stroke.tobytes(), edge.tobytes(), fill.tobytes())
    )
    return offset, data


def _selector(file, left, right, text):
    """Two independently paletted halves of one 176-pixel wooden sign."""
    ink = Image.new("L", (176, 28))
    ink.paste(
        _type(text, (164, 22 if "Ў" in text else 20), "impact.ttf", 5, inset=2),
        (6, 2 if "Ў" in text else 4),
    )
    # A raised upper-left edge, with the shadow one pixel down and right.
    shine = Image.new("L", ink.size)
    shine.paste(ink, (-1, -1))
    shade = Image.new("L", ink.size)
    shade.paste(ink, (1, 1))
    # These are the colour stops used by the PAL lettering, by source X.
    ramp = (
        (0, 2),
        (17, 5),
        (37, 6),
        (50, 7),
        (57, 9),
        (72, 11),
        (81, 13),
        (88, 5),
        (105, 10),
        (116, 11),
        (123, 8),
        (135, 12),
        (143, 4),
        (158, 7),
    )
    for i, slot in enumerate((left, right)):
        source = slot.indices(file)
        # Keep the original frame and wood grain. Restore wood obscured by
        # English type from unpainted areas in the same column.
        wood = (8, 10, 12) if not i else (0, 3, 6)
        ground = source.copy()
        for u in range(0 if i else 4, 83 if i else 88):
            sample = [y for y in range(1, 27) if source.getpixel((u, y)) in wood]
            if not sample:
                raise ValueError(f"Unknown PAL sign texture at {slot.offset:#x}")
            for y in range(3, 26):
                if y not in sample:
                    v = min(sample, key=lambda row: abs(y - row))
                    ground.putpixel((u, y), source.getpixel((u, v)))
        pixels = []
        for y in range(28):
            for u in range(88):
                x = u + 88 * i
                pos = (x, y)
                k = ground.getpixel((u, y))
                a = ink.getpixel(pos)
                highlight, shadow = shine.getpixel(pos), shade.getpixel(pos)
                if highlight > 100:
                    k = 2 if i else 15
                elif shadow > 100:
                    k = i
                if a >= 150:
                    k = next(c for start, c in reversed(ramp) if start <= x)
                elif a > 55:
                    if shadow > highlight:
                        k = (14 if x > 120 else 15) if i else (1 if x < 42 else 4)
                    else:
                        k = 13 if i else 14
                pixels.append(k)
        yield slot.offset, _pack(bytes(pixels))


_CLEAN = {
    # CRC of each original English IMAGE byte range, excluding any padding,
    # register packets and palettes. Repeated plates share the same bitmap.
    **{0x10B9AEE0 + i * 0x2D240: 0x4CA8BA2D for i in range(5)},
    0x10C62F20: 0xF9B0E5A8,
    0x10C634F0: 0x9E4B8138,
    0x10CCA390: 0x0D30F10B,
    0x10CE2810: 0xD085D6B6,
    0x1149FA20: 0xF9B0E5A8,
    0x1149FFF0: 0x9E4B8138,
    0x11B77330: 0x0CCEAFB7,
    0x13968468: 0x7C7AC698,
    0x13969010: 0xEA93CA35,
    0x13969750: 0xBDD3003F,
}


def _validate(file, changes):
    if len(changes) != len(_CLEAN) or set(off for off, _ in changes) != _CLEAN.keys():
        raise ValueError("Разметка текстур меню не совпадает с Klonoa 2 PAL.")
    previous_end = 0
    for offset, data in changes:
        if offset < previous_end or zlib.crc32(_read(file, offset, len(data))) != _CLEAN[offset]:
            raise ValueError(f"Исходная текстура KLDATA1.BIN изменена по адресу {offset:#x}.")
        previous_end = offset + len(data)


def patches(root: Path, lang: str):
    """Yield KLDATA1 offsets and byte replacements. All source files stay read-only."""
    if lang not in _TEXT:
        return
    root = Path(root)
    disc = root.parent if root.is_file() else root
    if not (disc / "KLDATA1.BIN").is_file():
        disc = root / "PAL" / "disc"
    changes = sorted(_render(disc, lang))
    with (disc / "KLDATA1.BIN").open("rb") as file:
        _validate(file, changes)
    yield from changes


def _render(disc, lang):
    hello, start, title, caption, by, rights = _TEXT[lang]
    common = system(disc)
    logo = system(disc, 60)
    select = system(disc, 68)
    with (disc / "KLDATA1.BIN").open("rb") as file:
        # A second two-line stamp contains KLONOA2 and a five-pixel subtitle.
        yield _stamp(file, common[0, 43], title)
        slot = common[0, 48]
        yield slot.offset, _pack(_alpha_text(file, slot, hello, (1, 2, 158, 18), tracking=5))
        slot = common[0, 49]
        # Preserve the physical START button name and the NAMCO wordmark.
        yield (
            slot.offset,
            _pack(_alpha_text(file, slot, start, (1, 2, 72, 17), "comicbd.ttf", bounds=(0, 78))),
        )
        for n in range(5):
            slot = logo[n, 1]
            image = _alpha_text(file, slot, by, (83, 71, 134, 16), "comicbd.ttf", bounds=(80, 222))
            yield slot.offset + 68 * 192, _pack(image[68 * 384 : 91 * 384])
        slot = logo[10, 0]
        yield _subtitle(file, slot, title)
        # Leave the original trade marks, date, company name and punctuation.
        height = 17 if "Щ" in rights else 15
        image = _alpha_text(
            file, slot, rights, (341, 358, 197, height), "GOTHIC.TTF", bounds=(341, 538)
        )
        yield slot.offset + 357 * slot.width, image[357 * slot.width : 377 * slot.width]
        for bank, n in [(logo, 5), (select, 0)]:
            yield from _selector(file, bank[n, 10], bank[n, 11], caption)
        number = system(disc, 70)[0, 7]
        yield number.offset, _pack(_alpha_text(file, number, "№", (5, 2, 33, 17), "trebucit.ttf"))
