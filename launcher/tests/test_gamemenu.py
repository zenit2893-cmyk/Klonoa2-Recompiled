"""Verify the guest's own string pool, fonts and private disc installation."""

from pathlib import Path

import pytest

from ps2launcher import devletters, devlocal, devnotices
from ps2launcher.devgamemenu import VISIONS
from ps2launcher.kl_profile import LEVELS

PAL = Path(__file__).resolve().parents[2] / "PAL"


def test_levels_and_text_are_consistent():
    assert set(VISIONS) == {zone >> 8 for zone in LEVELS}
    assert VISIONS[11] == devlocal.ITEMS[0x5F]
    assert len(devlocal.ITEMS) == 275
    assert all(len(words) == 3 and all(words) for words in devlocal.ITEMS.values())


@pytest.mark.parametrize("lang", devlocal.LANGUAGES)
def test_translated_glyphs(lang):
    if not (PAL / devlocal.BOOT).exists():
        pytest.skip("Optional local PAL project unavailable")
    source = (PAL / devlocal.BOOT).read_bytes()
    result = devlocal.patch_boot(source, lang)
    assert len(source) == len(result)
    end = devlocal.TABLE + 4 * devlocal.COUNT - devlocal.BASE
    assert result[end:] == source[end:]
    glyphs = devletters.mapping(lang)
    keys = devnotices.keyboard(lang)
    for i in range(devlocal.COUNT):
        row = devlocal.read_row(result, i)
        original = devlocal.read_row(source, i)
        assert row[0] == original[0] and row[-1] == 0
        if i in devlocal.ITEMS:
            text = devlocal.ITEMS[i][devlocal.LANGUAGES.index(lang)]
            assert [g for g in row[1:] if g > 0] == [glyphs[c] for c in text if not c.isspace()]
            assert sum(g <= -1000 for g in row[1:]) >= text.count("\n")
        elif i in keys:
            assert list(row) == keys[i]
        else:
            assert original == row and all(g <= 0 for g in row[1:])


def test_install_replaces_hardlinks_without_writing_originals(tmp_path, monkeypatch):
    src = tmp_path / "source"
    disc = tmp_path / "dev" / "disc"
    src.mkdir()
    disc.mkdir(parents=True)
    for name in (devlocal.BANK, devlocal.BOOT, "HEADPACK.BIN"):
        (src / name).write_bytes(b"012345")
        (disc / name).hardlink_to(src / name)
    monkeypatch.setattr(devlocal, "patch_boot", lambda original, lang: lang.encode() + original[2:])
    monkeypatch.setattr(devlocal, "_generators", lambda: (devletters,))
    monkeypatch.setattr(devletters, "patches", lambda root, lang: [(1, lang.encode())])
    for lang in ("uk", "ru", "be", "be", "uk"):
        devlocal.install(src, disc, lang)
        assert (disc / devlocal.BOOT).read_bytes() == lang.encode() + b"2345"
        assert (disc / devlocal.BANK).read_bytes() == b"0" + lang.encode() + b"345"
        assert (src / devlocal.BOOT).read_bytes() == (src / devlocal.BANK).read_bytes() == b"012345"


def test_no_host_translation():
    source = Path(devlocal.__file__).with_name("devvideo.inc").read_text(encoding="utf-8-sig")
    for marker in ("DrawText(", "DrawTextEx(", "klGameMenu", "klDialogue", "klVisionName"):
        assert marker not in source


def test_cyrillic_names_survive_language_switch():
    chars = "".join(devletters.ALPHABETS.values())
    letters = set(chars + chars.lower())
    layouts = [devletters.mapping(lang) for lang in devlocal.LANGUAGES]
    assert layouts[0] == layouts[1] == layouts[2]
    assert len({layouts[0][char] for char in letters}) == len(letters)
    assert max(layouts[0].values()) <= 133
