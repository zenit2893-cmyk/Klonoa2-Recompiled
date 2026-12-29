"""Exercise editor translations and monitor output without a game process."""

import os
from string import Formatter

import pytest

from ps2launcher.developer import Lab, Monitor
from ps2launcher.gui.devtext import LANGUAGES, MESSAGES, STRINGS, EditorText
from ps2launcher.models import GameProject


def test_catalogue_format_fields():
    def fields(text):
        return sorted(
            (slot, fmt) for _, slot, fmt, _ in Formatter().parse(text) if slot is not None
        )

    for row in [*STRINGS.values(), *MESSAGES]:
        assert len(row) == len(LANGUAGES) and all(row)
        assert all(fields(row[0]) == fields(text) for text in row[1:]), row


def test_monitor_text():
    m = Monitor()
    m.feed("[perf] guest_vps=60.0 audio_underruns=+2 audio_dropped_frames=+1")
    m.feed("[frames] changed_fps=59.99")
    assert EditorText("ru").performance(m.metrics) == m.performance()
    for lang, text in (("uk", "Втрати"), ("be", "Страты"), ("en", "Dropped frames")):
        ui = EditorText(lang)
        line = ui.performance(m.metrics)
        assert text in line and "59.99" in line and "60.0" in line
        assert ui.message("[GPU] Vulkan") == "[GPU] Vulkan"
        assert "{name}.cpp" in ui.message("Неизвестный исходник {name}.cpp")
        for row in MESSAGES:
            assert ui.message(row[0].format("code.cpp")) == row[ui.column].format("code.cpp")


@pytest.mark.parametrize(
    "language,tab,ready,stats,alert",
    [
        ("uk", "Меню налагодження", "Потрібна збірка", "Влучання", "Тривале падіння"),
        ("be", "Меню адладкі", "Патрэбна зборка", "Траплянні", "Доўгае падзенне"),
        ("ru", "Отладочное меню", "Нужна сборка", "Попадания", "Длительное падение"),
        ("en", "Debug menu", "Build required", "Hits", "Long fall"),
        ("other", "Отладочное меню", "Нужна сборка", "Попадания", "Длительное падение"),
    ],
)
def test_localized_editor(tmp_path, language, tab, ready, stats, alert):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from ps2launcher.gui.developer import DeveloperDialog

    app = QApplication.instance() or QApplication([])
    project = GameProject("TEST_000.00", tmp_path, output_dir=tmp_path)
    project.run.extra_env["KL_LANG"] = language
    (tmp_path / "test_0x1B25F8.cpp").write_text("// 0x1b25f8: nop", encoding="utf-8")
    lab = Lab(project, None)
    lab.pal = True
    d = DeveloperDialog(lab)
    try:
        assert d.tabs.tabText(1) == tab
        assert d.state.text() == ready
        assert d.level.itemData(1) == 0x100
        assert d.edit.toPlainText() == "// 0x1b25f8: nop"
        for i in range(4):
            d.monitor.feed(
                f"[lab] seq=1 level=0200 mode=2 frame={i} player=1 hp=3 lives=8 x=0 y={i * 40} z=0 rays=3 blocks=1 hits=0 invalid=0 near=65535"
            )
            d.show_sample()
        assert stats in d.stats.text() and "12" in d.stats.text()
        assert alert in d.alert.text()
        assert "0200" in d.coords.text() and "120" in d.coords.text()
        d.trace()
        assert "[trace]" in d.edit.toPlainText()
        d.save()
        assert d.ui("saved") == d.note.text()
    finally:
        d.edit.document().setModified(False)
        d.close()
        app.processEvents()


def test_f9_level_picker(tmp_path, monkeypatch):
    """A selected zone can launch directly. A live session needs confirmation."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from ps2launcher.gui import developer as gui
    from ps2launcher.kl_profile import LEVELS
    from types import SimpleNamespace

    app = QApplication.instance() or QApplication([])
    project = GameProject("TEST_000.00", tmp_path, output_dir=tmp_path)
    project.run.extra_env["KL_LANG"] = "en"
    (tmp_path / "test_0x1B25F8.cpp").write_text("// 0x1b25f8: nop", encoding="utf-8")
    lab = Lab(project, None)
    lab.pal = True
    monkeypatch.setattr(lab, "built", lambda: True)
    monkeypatch.setattr(gui, "level_names", lambda root, lang: {1: "Sea of Tears"})
    started = []
    restarted = []
    monkeypatch.setattr(lab, "start", started.append)
    monkeypatch.setattr(lab, "restart", lambda proc, zone: restarted.append((proc, zone)))
    d = gui.DeveloperDialog(lab)
    try:
        monkeypatch.setattr(d, "run_job", lambda fn, done: fn(None))
        assert not d.warp.isEnabled()
        assert d.level.count() == len(LEVELS) + 1
        assert "Sea of Tears" in d.level.itemText(1)
        for index, zone in enumerate(LEVELS, 1):
            d.level.setCurrentIndex(index)
            assert d.level.currentData() == zone and d.warp.isEnabled()
            d.warp.click()
        assert started == LEVELS
        d.proc = SimpleNamespace(poll=lambda: None)
        d.refresh()
        assert not d.launch.isEnabled() and d.warp.isEnabled()
        monkeypatch.setattr(d, "confirm", lambda title, prompt: False)
        d.warp.click()
        assert not restarted
        monkeypatch.setattr(d, "confirm", lambda title, prompt: True)
        d.warp.click()
        assert restarted == [(d.proc, LEVELS[-1])]
    finally:
        d.proc = None
        d.close()
        app.processEvents()
