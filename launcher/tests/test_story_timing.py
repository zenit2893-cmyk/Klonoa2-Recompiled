import json

import pytest

from kltext import native
from ps2launcher.devdialogue import catalogue
from ps2launcher.devstory import CUES, cue_points, triggers


def test_ellipses_use_the_same_atlas_pixels_and_fade_in_stages():
    glyphs, _ = json.loads((native.BASE / "font4.json").read_text(encoding="utf-8"))
    sprites = native.layout("…", [(0, 8)], glyphs)[2:]
    u, v, width = glyphs["…"]
    assert [s[-1] for s in sprites] == [2, 4, 7]
    assert [s[0] for s in sprites] == [native.LEFT, native.LEFT + 6, native.LEFT + 12]
    assert [s[2] for s in sprites] == [u, u + 6, u + 12]
    assert all(s[3] == v for s in sprites)
    assert sum(s[4] for s in sprites) == sum(s[5] for s in sprites) == width


def test_every_spoken_span_in_all_three_languages_keeps_pal_endpoints():
    glyphs, voices = json.loads((native.BASE / "font4.json").read_text(encoding="utf-8"))
    for i, (key, texts) in catalogue().items():
        cues = CUES.get(i, ())
        for text in texts:
            sprites = native.layout(text, voices[key], glyphs, cues)
            at = [s[-1] for s in sprites]
            assert at == sorted(at)
            assert len(at) <= native.LIMIT
            start = 0
            for _, count in voices[key]:
                assert {start, start + 1, start + 2, start + count - 1} <= set(at)
                start += count
            for pause in cues:
                assert pause - 1 in at and pause in at


def test_pause_uses_punctuation_and_handles_future_abbreviated_lines():
    assert list(triggers("Ну? Идём", 2, 14, (7,)))[2:4] == [6, 7]
    assert list(triggers("ОК", 3, 10, (4, 6, 8))) == [3, 9]


def test_cue_index_matches_local_pal_stream():
    from kltext.collect import ROOT, pages

    if not (ROOT / "PAL/disc/KLDATA1.BIN").is_file():
        pytest.skip("Optional PAL archive not installed")
    assert CUES == {
        i: c for i, (_, words, _) in enumerate(pages()) if (c := cue_points(words))
    }
