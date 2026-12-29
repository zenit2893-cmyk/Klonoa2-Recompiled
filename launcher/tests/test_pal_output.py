"""Cross-check the PAL menu text, dialog keys, CPU baseline and measured display mode."""

import re

from ps2launcher.devbench import summarize
from ps2launcher.devdialogue import catalogue, install
from ps2launcher.devgamemenu import VISIONS
from ps2launcher.devlocal import ITEMS
from ps2launcher.devperf import _portable_vu


def test_catalogue_complete_and_unambiguous(tmp_path):
    pages = catalogue()
    assert sorted(pages) == list(range(619))
    keys = {}
    for key, texts in pages.values():
        assert re.fullmatch(r"[a-fA-F0-9]{16}", key)
        assert len(texts) == 3 and all(texts)
        assert keys.setdefault(key, texts) == texts
        assert len({text.count(" / ") for text in texts}) == 1
    assert len(keys) == 593
    install(tmp_path)
    rows = (tmp_path / "kl_dialogue.tsv").read_text(encoding="utf-8").splitlines()
    assert len(rows) == len(pages)
    assert all(len(s.split("\t")) == 5 for s in rows)


def test_all_characters_available_in_pal_font():
    strings = [s for _, row in catalogue().values() for s in row]
    for row in [*ITEMS.values(), *VISIONS.values()]:
        strings.extend(row[-3:])
    assert all(
        c == "\n" or 32 <= ord(c) <= 126 or 0x400 <= ord(c) <= 0x45F or c in "Ґґ–—’“”…«»№·ʼ"
        for s in strings
        for c in s
    )


def test_independent_sse_lanes():
    text = """inline __m256 normalizePair(__m128 a,__m128 b) {
}
inline void calc() {
    const auto xy=normalizePair(_mm_loadu_ps(s.vf[fs]),_mm_loadu_ps(s.vf[ft]));
    auto a=_mm256_castps256_ps128(xy);
    auto b=_mm256_extractf128_ps(xy,1);
    use(a,b);
}"""
    out = _portable_vu(text)
    assert "256" not in out
    assert out.count("norm(_mm_loadu_ps") == 2 and "use(a,b)" in out


def test_measure_actual_output(tmp_path):
    f = tmp_path / "capture.log"
    f.write_text("""[GPU] Vulkan Radeon
[video] window=1280x720 output=3840x2160 aspect=16:9 filter=sharp offscreen=1
[frames] changed_fps=20.00 max_gap_ms=200
[frames] changed_fps=58.00 max_gap_ms=40
[frames] changed_fps=60.00 max_gap_ms=17
""")
    measured = summarize(f, 0x200)
    assert measured["adapter"] == "Radeon"
    assert measured["output"] == "3840x2160" and measured["aspect"] == "16:9"
    assert measured["filtering"] == "sharp"
    assert measured["changed_fps_avg"] == 59
    assert measured["min_changed_fps"] == 58 and measured["max_upload_gap_ms"] == 40
