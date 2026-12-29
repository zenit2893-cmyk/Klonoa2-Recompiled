"""Verify that PAL render resolution survives INI reload and child-process setup."""

import os
from types import SimpleNamespace

import pytest

from ps2launcher.models import GameProject
from ps2launcher.runner import runner_env

QSettings = pytest.importorskip("PySide6.QtCore").QSettings

from ps2launcher.gui.lunatea_settings import launch_env  # noqa: E402


@pytest.mark.parametrize("scale", [1, 2, 3, 4])
@pytest.mark.parametrize("height", ["system", "720", "2160"])
def test_internal_and_output_resolution_are_independent(tmp_path, monkeypatch, scale, height):
    ini = str(tmp_path / "settings.ini")
    settings = QSettings(ini, QSettings.Format.IniFormat)
    settings.setValue("render_scale", scale)
    settings.setValue("height", height)
    settings.setValue("performance", "eco")
    settings.sync()
    project = GameProject("SCES_503.54", tmp_path)
    project.run.extra_env = launch_env(QSettings(ini, QSettings.Format.IniFormat))
    monkeypatch.setenv("KL_RENDER_SCALE", "9")
    monkeypatch.setenv("KL_HEIGHT", "1080")
    tc = SimpleNamespace(env_path_prepend=[], cc=tmp_path / "cc", cxx=tmp_path / "c++")
    env = runner_env(project, tc)
    assert env["KL_RENDER_SCALE"] == str(scale)
    assert env.get("KL_HEIGHT") == (None if height == "system" else height)
    assert env["KL_ECO"] == "1"
    assert os.environ["KL_RENDER_SCALE"] == "9"


@pytest.mark.parametrize("bad_value", [None, "", 0, -1, 5, "3×", "1.5", "invalid"])
def test_old_and_invalid_settings_keep_native_scale(tmp_path, bad_value):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    if bad_value is not None:
        settings.setValue("render_scale", bad_value)
    assert launch_env(settings)["KL_RENDER_SCALE"] == "1"
