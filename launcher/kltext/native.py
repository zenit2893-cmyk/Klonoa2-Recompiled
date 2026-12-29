"""Compile page layouts for the 640-pixel interlaced dialogue window."""

import json
import struct
import zlib
from pathlib import Path
from unicodedata import normalize

from ps2launcher.devstory import CUES, triggers

BASE = Path(__file__).parent
LEFT = 135
WIDTH = 457
SPACE = 5
LIMIT = (0x4000 - 0x130 - 9 * 16) // 96


# Penalize dangling prepositions or opening punctuation, without forcing a
# fourth row or shrinking the entire page for a purely stylistic preference.
KEEP = frozenset(
    "в во с со к ко у ў о об а и і на да до з із зі по за не я но але от ад из без для під од пры та — – « „".split()
)


def wrap(text, glyphs, scale):
    words = text.split()
    if not words:
        raise ValueError("Empty line of dialogue")
    # Generated cells include a one-pixel side bearing. Original cells use
    # a separate inter-letter advance in the PAL drawing routine.
    tokens = [
        [(*glyphs[c], glyphs[c][2] + int(96 <= glyphs[c][1] < 192)) for c in word] for word in words
    ]
    widths = [sum(a for _, _, _, a in word) for word in tokens]
    n = len(words)
    # Choose the fewest lines first. For ties favor an even rag, with a
    # modest preference for a shorter final line. Punctuation stays attached.
    best = [(100, 0, n)] * n + [(0, 0, n)]
    for i in reversed(range(n)):
        width = -SPACE
        for j in range(i, n):
            width += widths[j] + SPACE
            used = width * scale
            if used > WIDTH:
                break
            lines, score, _ = best[j + 1]
            if lines >= 3:
                continue
            score += (WIDTH - used) ** 2 * (0.62 if j + 1 == n else 1)
            if j + 1 < n and words[j].lower() in KEEP:
                score += WIDTH**2 * 0.22
            if j + 1 < n and words[j + 1] in ("!", "?", "…", "»", "?!", "!?"):
                score += WIDTH**2
            best[i] = min(best[i], (lines + 1, score, j + 1))
    seq = []
    lines = best[0][0]
    if lines > 3:
        return 100, []
    first = 0
    for y in range(lines):
        x = 0
        end = best[first][2]
        for word in tokens[first:end]:
            for u, v, width, advance in word:
                x0 = round(x * scale)
                x1 = round((x + width) * scale)
                seq.append((x0 + LEFT, y, u, v, width, x1 - x0))
                x += advance
            x += SPACE
        first = end
    return lines, seq


def layout(text, voices, glyphs, cues=()):
    phrases = normalize("NFC", text).split(" / ")
    if len(phrases) != len(voices):
        raise ValueError("Speaker count differs from PAL")
    for step in range(100, 40, -2):
        groups = [wrap(phrase, glyphs, step / 100) for phrase in phrases]
        if sum(lines for lines, _ in groups) <= 3:
            break
    else:
        raise ValueError("Page exceeds PAL text area")
    row = 0
    base = 0
    result = []
    for (actor, count), (lines, seq), phrase in zip(voices, groups, phrases, strict=True):
        result.append((40, 199 + row * 14, actor % 6 * 80, actor // 6 * 24, 80, 80, base))
        # The second source sprite is always the colon after the name.
        u, v, w = glyphs[":"]
        result.append((125, 199 + row * 14, u, v, w, w, base + 1))
        # The Cyrillic atlas stores an ellipsis in a single cell. Split at
        # its transparent columns so the three dots can appear in sequence
        # without changing line wrapping, UV coverage or the final image.
        timed = []
        words = " ".join(phrase.split())
        for char, (x, y, u, v, w, sw) in zip(words.replace(" ", ""), seq, strict=True):
            y = 199 + (y + row) * 14
            if char == "…" and w == 17:
                for a, b in ((0, 6), (6, 12), (12, 17)):
                    left = round(a * sw / w)
                    timed.append((x + left, y, u + a, v, b - a, round(b * sw / w) - left))
            else:
                timed.append((x, y, u, v, w, sw))
        if glyphs.get("…", (0, 0, 0))[2] == 17:
            words = words.replace("…", "...")
        times = triggers(words, base + 2, base + count, cues)
        result.extend((*sprite, t) for sprite, t in zip(timed, times, strict=True))
        row += lines
        base += count
    if len(result) > LIMIT:
        raise ValueError("PAL scratchpad limit exceeded")
    return result


def pack(pages):
    glyphs, voices = json.loads((BASE / "font4.json").read_text(encoding="utf-8"))
    data = bytearray(zlib.decompress((BASE / "font4.bin").read_bytes()))
    if len(data) != 3 * 336 * 256:
        raise ValueError("PAL font file is incomplete")
    for ident, (key, translations) in pages.items():
        for lang, text in enumerate(translations):
            if not text:
                continue
            try:
                sprites = layout(text, voices[key], glyphs, CUES.get(ident, ()))
            except (ValueError, KeyError) as err:
                raise ValueError(f"PAL dialogue {ident:04d} ({lang}): {err}") from err
            data += struct.pack("<QIII", int(key, 16), lang, ident, len(sprites))
            for sprite in sprites:
                data += struct.pack("<7H", *sprite)
    return bytes(data)
