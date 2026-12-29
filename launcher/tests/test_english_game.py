"""English is the unmodified PAL disc, including after a localised launch."""

import shutil
from pathlib import Path

import pytest

from ps2launcher import devdialogue, devgamemenu, devletters, devlocal
from ps2launcher.kl_profile import LEVELS


@pytest.mark.parametrize("links", [True, False])
def test_english_restores_both_files_after_language_switch(tmp_path, monkeypatch, links):
    source = tmp_path / "source"
    disc = tmp_path / "developer/disc"
    source.mkdir()
    disc.mkdir(parents=True)
    if not links:
        def no_link(*args):
            raise OSError("no hard links")
        monkeypatch.setattr(devlocal.os, "link", no_link)
    for name in (devlocal.BANK, devlocal.BOOT, "HEADPACK.BIN"):
        (source / name).write_bytes(b"en-native")
    (disc / "mc0").mkdir()
    save = disc / "mc0" / "data"
    save.write_bytes(b"original")
    monkeypatch.setattr(devlocal, "_generators", lambda: (devletters,))
    monkeypatch.setattr(devlocal, "patch_boot", lambda original, lang: lang.encode() + original[2:])
    monkeypatch.setattr(devletters, "patches", lambda root, lang: [(0, lang.encode())])
    for language in ("en", "ru", "en", "uk", "en", "be", "en", "en"):
        devlocal.install(source, disc, language)
        for name in (devlocal.BOOT, devlocal.BANK):
            assert (source / name).read_bytes() == b"en-native"
            assert (disc / name).read_bytes() == language.encode() + b"-native"
        assert save.read_bytes() == b"original"
    assert not (disc.parent / "locales/en").exists()


def test_english_dialogue_does_not_depend_on_cyrillic_resources(tmp_path, monkeypatch):
    devdialogue.install(tmp_path, "uk")
    assert (tmp_path / "kl_font4.bin").exists()
    monkeypatch.setattr(devdialogue, "catalogue", lambda: pytest.fail("unexpected language pack"))
    devdialogue.install(tmp_path, "en")
    devdialogue.install(tmp_path, "en")
    assert not (tmp_path / "kl_font4.bin").exists()
    assert not (tmp_path / "kl_dialogue.tsv").exists()


def test_english_level_names_require_valid_boot(tmp_path):
    assert devgamemenu.names(None, "en") == {}
    boot = tmp_path / "launcher-games" / devlocal.BOOT / "disc" / devlocal.BOOT
    boot.parent.mkdir(parents=True)
    boot.write_bytes(b"invalid")
    assert devgamemenu.names(tmp_path, "en") == {}
    for i, lang in enumerate(devlocal.LANGUAGES):
        labels = devgamemenu.names(tmp_path, lang)
        assert labels == {zone: titles[i] for zone, titles in devgamemenu.VISIONS.items()}


def test_english_level_names_from_local_pal(tmp_path):
    original = Path(__file__).resolve().parents[2] / "PAL" / devlocal.BOOT
    if not original.is_file():
        pytest.skip("Optional PAL disc unavailable")
    boot = tmp_path / "launcher-games" / devlocal.BOOT / "disc" / devlocal.BOOT
    boot.parent.mkdir(parents=True)
    shutil.copyfile(original, boot)
    titles = devgamemenu.names(tmp_path, "en")
    assert set(titles) == {zone >> 8 for zone in LEVELS}
    assert all(text and text.isascii() and text == text.strip() for text in titles.values())
    assert titles[1] == "Sea of Tears"
    assert titles[11] == "Maze of Memories"
    assert titles[27] == "King of Sorrow"
