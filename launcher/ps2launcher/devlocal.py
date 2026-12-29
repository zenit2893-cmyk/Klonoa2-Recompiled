"""Install the PAL localisation in private game files without writing through disc links."""

import hashlib
import os
import shutil
import struct
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from . import devhudtext, devletters, devmenuitems, devnotices, devworld
from .models import LauncherError

BASE = 0xFF000
POOL = 0x35C1D8
TABLE = 0x3600E8
COUNT = 354
# These are column indices for replacement tables. English uses the original
# ELF, menu glyphs, keyboard and texture bank, so it has no replacement column.
LANGUAGES = ("ru", "uk", "be")
GAME_LANGUAGES = (*LANGUAGES, "en")
ITEMS = devmenuitems.ITEMS | devworld.ITEMS | devnotices.ITEMS | devhudtext.ITEMS
BOOT = "SCES_503.54"
BANK = "KLDATA1.BIN"


def pointer(data, addr):
    return struct.unpack_from("<I", data, addr - BASE)[0]


def read_row(data, index):
    start = pointer(data, TABLE + index * 4)
    if not POOL <= start < TABLE:
        raise LauncherError(f"PAL: неверный адрес текста {index:#x}")
    end = start + 2
    while end < TABLE and data[end - BASE : end - BASE + 2] != b"\0\0":
        end += 2
    if end >= TABLE:
        raise LauncherError("PAL: нет конца строки.")
    return struct.unpack_from(f"<{(end - start) // 2 + 1}h", data, start - BASE)


def _line(font, tokens, text, glyphs, advances, idx, n):
    def width(line):
        return sum(-g if g < 0 else advances[font, g] for g in line)

    new = [glyphs[c] for c in text]
    lead = -tokens[0] if tokens and tokens[0] < 0 else 0
    if 35 <= idx <= 71:
        lead = (426 - width(new)) // 2
    elif 0x12D <= idx <= 0x14B:
        # Save-file rows end just before the life icon. PAL right-justifies
        # this column, unlike the centred labels on the map.
        lead = 156 - width(new)
    elif idx == 0x16 and n:
        lead = 22
    elif lead and idx not in (0x4C, 0x4E, 0x4F, 0x151, 0x1C, 0x1D) and not 0x104 <= idx <= 0x10F:
        lead = (lead + width(tokens) - width(new)) // 2
    return ([-lead] if lead > 0 else []) + new


def _encode(original, idx, text, glyphs, advances):
    font, *words, _ = original
    lines = [[]]
    y = words.pop(0) if words and words[0] <= -1000 else None
    for word in words:
        if word <= -1000:
            lines.append([])
        else:
            lines[-1].append(word)
    translated = text.split("\n")
    result = [font]
    if 69 <= idx <= 71:
        result.append(-1000 - max(0, (246 - 30 * len(translated)) // 2))
    elif y is not None:
        result.append(min(-1001, y + 15 * (len(translated) - len(lines))))
    for n, line in enumerate(translated):
        if n:
            result.append(-1030)
        result.extend(_line(font, lines[min(n, len(lines) - 1)], line, glyphs, advances, idx, n))
    return [*result, 0]


def patch_boot(source, lang):
    data = bytearray(source)
    column = LANGUAGES.index(lang)
    glyphs = devletters.mapping(lang)
    for address, width in devletters.widths(lang).items():
        struct.pack_into("<H", data, address - BASE, width)
    advances = {}
    for font in (2, 3, 4, 6):
        table = pointer(data, 0x35C1B8 + 4 * font)
        for g in range(1, 134):
            offset = pointer(data, table + 4 * (g - 1)) + 12 - BASE
            advances[font, g] = struct.unpack_from("<H", data, offset)[0]

    keys = devnotices.keyboard(lang)
    pos = POOL
    placed = {}
    for idx in range(COUNT):
        original = read_row(source, idx)
        if idx in ITEMS:
            row = _encode(original, idx, ITEMS[idx][column], glyphs, advances)
        elif idx in keys:
            row = keys[idx]
        elif any(g > 0 for g in original[1:]):
            raise LauncherError(f"Нет перевода PAL {idx:#x}")
        else:
            row = original
        raw = struct.pack(f"<{len(row)}h", *row)
        if raw not in placed:
            if pos + len(raw) > TABLE:
                raise LauncherError("Не хватает места для текста PAL.")
            placed[raw] = pos
            data[pos - BASE : pos - BASE + len(raw)] = raw
            pos += len(raw)
        struct.pack_into("<I", data, TABLE + 4 * idx - BASE, placed[raw])
    return data


def _generators():
    from klassets import atlas

    from . import devvisions

    return (devletters, atlas, devvisions)


def _key(src, lang, modules):
    h = hashlib.sha256(lang.encode())
    for name in (BOOT, BANK, "HEADPACK.BIN"):
        info = (src / name).stat()
        h.update(struct.pack("<QQ", info.st_size, info.st_mtime_ns))
    if getattr(sys, "frozen", False):
        # PyInstaller stores the generators inside the executable's PYZ.
        h.update(Path(sys.executable).read_bytes())
        return h.hexdigest()
    for file in [
        __file__,
        *(m.__file__ for m in (*modules, devworld, devmenuitems, devnotices, devhudtext)),
    ]:
        h.update(Path(file).read_bytes())
    return h.hexdigest()


def _write_bank(root, original, target, modules, lang):
    shutil.copyfile(original, target)
    size = target.stat().st_size
    used = []
    with target.open("r+b") as output, original.open("rb") as source:
        for module in modules:
            for start, data in module.patches(root, lang):
                end = start + len(data)
                if start < 0 or end > size:
                    raise LauncherError("Текстура за пределами KLDATA1.")
                if any(start < b and end > a for a, b in used):
                    output.seek(start)
                    source.seek(start)
                    prev = output.read(len(data))
                    old = source.read(len(data))
                    merged = bytearray(prev)
                    for i, (x, y, z) in enumerate(zip(old, prev, data, strict=True)):
                        if x == z or y == z:
                            continue
                        for mask in (15, 240):
                            if (x ^ z) & mask:
                                if (x ^ y) & mask and (y ^ z) & mask:
                                    raise LauncherError(f"Конфликт текстур в {start + i:#x}")
                                merged[i] = (merged[i] & ~mask) | (z & mask)
                    data = merged
                output.seek(start)
                output.write(data)
                used.append((start, end))


def _activate(source, disc, stage):
    """Replace directory entries, never write through a link into the clean disc."""
    for name in (BOOT, BANK):
        dst = disc / name
        if dst.exists() and dst.samefile(source / name):
            continue
        try:
            os.link(source / name, stage / name)
        except OSError:
            shutil.copyfile(source / name, stage / name)
        os.replace(stage / name, dst)


def install(src, disc, lang):
    if lang not in GAME_LANGUAGES:
        raise LauncherError(f"Неизвестный язык PAL {lang!r}")
    if lang == "en":
        # Lab.start only mirrors missing files. A previous localised launch may
        # still have both a patched boot executable and a translated bank.
        with TemporaryDirectory(dir=disc.parent) as tmp:
            _activate(src, disc, Path(tmp))
        return
    modules = _generators()
    key = _key(src, lang, modules)
    cache = disc.parent / "locales" / lang
    cache.mkdir(parents=True, exist_ok=True)
    marker = cache / "version"
    names = (BOOT, BANK)
    with TemporaryDirectory(dir=cache) as tmp:
        stage = Path(tmp)
        if (
            not marker.exists()
            or marker.read_text("ascii") != key
            or any(
                not (cache / n).exists() or (cache / n).stat().st_size != (src / n).stat().st_size
                for n in names
            )
        ):
            (stage / BOOT).write_bytes(patch_boot((src / BOOT).read_bytes(), lang))
            _write_bank(src, src / BANK, stage / BANK, modules, lang)
            marker.unlink(missing_ok=True)
            for name in names:
                os.replace(stage / name, cache / name)
            marker.write_text(key, "ascii")
        _activate(cache, disc, stage)
