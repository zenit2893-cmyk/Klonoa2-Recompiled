"""Check PAL progressive output, typography and native language resources."""

import json
import re

import pytest

from klassets import atlas
from kltext import native
from ps2launcher import devfields
from ps2launcher.devdialogue import DATA, catalogue
from ps2launcher.devlocal import ITEMS, LANGUAGES
from ps2launcher.models import LauncherError


def test_progressive_origin_only_for_the_identified_pal_paths():
    src = DATA.parents[1] / "launcher-games" / "SCES_503.54" / "output"
    if not src.is_dir():
        pytest.skip("Optional PAL recompiler output unavailable")
    entries = (0x3021B8, 0x302638, 0x2133B8, 0x236048)
    originals = {}
    for entry in entries:
        name = f"sub_{entry:08X}_0x{entry:x}.cpp"
        originals[name] = (src / name).read_text(encoding="utf-8-sig")
    result = originals.copy()
    devfields.instrument(result)
    for entry, (name, code) in zip(entries, result.items(), strict=True):
        assert code.count("KL_ORIG_FIELDS") == 1
        assert code.count("0x7800") > originals[name].count("0x7800")
        assert "KL_WIDE" not in code
        if entry in entries[:2]:
            assert "GPR_U64(ctx, 5) != 0x6c00" in code
        else:
            assert "interlaced ? 0x7808 : 0x7800" in code
    # Decline to insert a patch if a targeted instruction has changed.
    for marker in ("0x302224:", "0x3026a4:", "0x213408:", "0x23679c:"):
        changed = {n: s.replace(marker, "unrecognized:") for n, s in originals.items()}
        with pytest.raises(LauncherError):
            devfields.instrument(changed)


def test_dialogue_speakers_and_unscaled_layout():
    glyphs, roles = json.loads((DATA / "font4.json").read_text(encoding="utf8"))
    script = (DATA / "source.tsv").read_text(encoding="utf-8-sig").splitlines()
    pages = catalogue()
    assert len(script) == len(pages)
    for row in script:
        ident, english = row.split("\t")
        key, texts = pages[int(ident)]
        speakers = roles[key]
        assert len(speakers) == 1 + english.count(" / ")
        for text in texts:
            parts = text.split(" / ")
            assert len(parts) == len(speakers)
            assert sum(native.wrap(part, glyphs, 1.0)[0] for part in parts) <= 3, (ident, text)
            sprites = native.layout(text, speakers, glyphs)
            assert len(sprites) <= native.LIMIT
            assert all(
                x + w <= native.LEFT + native.WIDTH and y <= 227 for x, y, _, _, _, w, _ in sprites
            )
            assert all(original == scaled for _, _, _, _, original, scaled, _ in sprites)
            assert sum(
                x == 125 and (u, v) == tuple(glyphs[":"][:2]) for x, _, u, v, *_ in sprites
            ) == len(speakers)


@pytest.mark.parametrize("index,lang", list(enumerate(LANGUAGES)))
def test_spelling_and_title_consistency(index, lang):
    pages = catalogue()
    text = "\n".join(words[index] for _, words in pages.values())
    assert not re.search(("[іїўєґ]", "[ёыэъў]", "[ищъїєґ]")[index], text, re.I)
    title = ITEMS[0xC5][index]
    assert atlas._TEXT[lang][2] == title
    assert title.lower().split()[1] in pages[431][1][index].lower()
    assert "..." not in text
    assert "'" not in text


@pytest.mark.parametrize("language", LANGUAGES)
def test_save_names_stop_before_the_life_counter(language):
    import struct

    from ps2launcher import devlocal as dl

    boot = DATA.parents[1] / "PAL" / dl.BOOT
    if not boot.is_file():
        pytest.skip("Optional PAL disc unavailable")
    binary = dl.patch_boot(boot.read_bytes(), language)
    for index in range(0x12D, 0x14C):
        font, *tokens, _ = dl.read_row(binary, index)
        table = dl.pointer(binary, 0x35C1B8 + font * 4)
        width = 0
        for g in tokens:
            if g < 0:
                width -= g
            else:
                address = dl.pointer(binary, table + (g - 1) * 4)
                width += struct.unpack_from("<H", binary, address + 12 - dl.BASE)[0]
        assert width == 156, (index, language, width)
