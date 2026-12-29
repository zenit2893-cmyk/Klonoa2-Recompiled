import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QPoint, QSettings, Qt, QTemporaryDir
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from ps2launcher.gui.lunatea import LEVELS, SERIAL, Lunatea
    from ps2launcher.gui.lunatea_settings import LANGUAGES, STRINGS, launch_env
except ImportError as exc:
    if exc.name != "PySide6":
        raise
    raise unittest.SkipTest("GUI extra required") from exc


class TestLunatea(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = QTemporaryDir()
        settings = QSettings(self.temp.path() + "/test.ini", QSettings.Format.IniFormat)
        w = self.w = Lunatea(self.temp.path(), settings)
        w.resize(1280, 720)
        w.show()
        self.app.processEvents()

    def tearDown(self):
        self.w.close()
        self.app.processEvents()

    def press(self, k):
        QTest.keyClick(self.w, k)
        self.app.processEvents()

    def click(self, x, y):
        QTest.mouseClick(self.w, Qt.LeftButton, pos=QPoint(x, y))
        self.app.processEvents()

    def test_select(self):
        self.click(265, 415)
        self.assertEqual(self.w.page, "levels")
        self.assertTrue(all(i in self.w.actions for i in range(len(LEVELS))))
        with patch.object(self.w, "start") as launch:
            self.press(Qt.Key_Down)
            self.press(Qt.Key_Left)
            self.press(Qt.Key_Return)
            launch.assert_called_once_with(LEVELS[5])
        self.press(Qt.Key_Escape)
        self.assertEqual(self.w.index, 1)
        self.press(Qt.Key_Up)
        with patch.object(self.w, "start") as launch:
            self.press(Qt.Key_Return)
            launch.assert_called_once_with()

    def test_scaled_controls(self):
        self.w.resize(960, 540)
        self.app.processEvents()
        self.click(205, 426)
        self.assertEqual(self.w.page, "keys")
        self.click(62, 512)
        self.assertEqual(self.w.page, "home")
        with patch.object(self.w, "editor") as edit:
            self.press(Qt.Key_F9)
            edit.assert_called_once()

    def test_no_developer_badge_or_click_target(self):
        with patch.object(self.w, "editor") as edit:
            for language in LANGUAGES:
                with self.subTest(language=language):
                    self.assertEqual(self.w.language, language)
                    self.assertNotIn("edit", self.w.actions)
                    self.click(1106, 682)
                    edit.assert_not_called()
                    self.press(Qt.Key_L)

    def test_live_session(self):
        from PySide6.QtWidgets import QMessageBox

        p = self.w.proc = Mock()
        p.poll.return_value = None
        with (
            patch.object(self.w, "make_lab") as backend,
            patch.object(QMessageBox, "exec") as ask,
        ):
            ask.return_value = QMessageBox.StandardButton.No
            self.w.start(0x0200)
            backend.assert_not_called()
            self.assertIs(self.w.proc, p)
            ask.return_value = QMessageBox.StandardButton.Yes
            self.w.start(0x0200)
            backend.return_value.restart.assert_called_once_with(p, 0x0200)
            self.assertIs(self.w.proc, backend.return_value.restart.return_value)

    def test_settings(self):
        self.click(215, 499)
        self.click(680, 298)
        self.assertEqual(self.w.opts[1], 85)
        self.press(Qt.Key_Down)
        self.press(Qt.Key_Right)
        with (
            patch("ps2launcher.gui.lunatea.RealBackend") as back,
            patch("ps2launcher.gui.lunatea.Lab"),
        ):
            b = back.return_value
            game = Mock()
            game.run.extra_env = {"KL_LAB_RUN": "1"}
            b.get.return_value = game
            self.w.make_lab()
            b.get.assert_called_once_with(SERIAL)
            self.assertEqual(game.run.extra_env["KL_GAME_VOLUME"], "85")
            self.assertEqual(game.run.extra_env["KL_SHOW_FPS"], "1")
            self.assertIsNone(game.run.extra_env["KL_LAB_RUN"])

    def test_graphics_defaults_and_persistence(self):
        opts = launch_env(self.w.settings)
        self.assertEqual(opts["KL_LANG"], "ru")
        self.assertEqual(opts["KL_WIDE"], "1")
        self.assertEqual(opts["KL_HEIGHT"], "720")
        self.assertEqual(opts["KL_FILTER"], "linear")
        self.assertEqual(opts["KL_DEVICE"], "auto")
        self.assertIsNone(opts["KL_ECO"])
        self.click(215, 499)
        self.press(Qt.Key_Tab)
        self.assertEqual(self.w.page, "graphics")
        def arrow(name, direction):
            i = self.w.option_names.index(name)
            center = self.w.actions[(i, direction)].center()
            self.click(round(center.x()), round(center.y()))

        arrow("aspect", -1)
        arrow("height", -1)
        self.assertIsNone(launch_env(self.w.settings)["KL_HEIGHT"])
        self.press(Qt.Key_Left)
        arrow("render_scale", -1)
        arrow("filter", 1)
        arrow("performance", 1)
        arrow("device", -1)
        self.w.settings.sync()
        env = launch_env(QSettings(self.w.settings.fileName(), QSettings.IniFormat))
        self.assertIsNone(env["KL_WIDE"])
        self.assertEqual(env["KL_HEIGHT"], "2160")
        self.assertEqual(env["KL_RENDER_SCALE"], "4")
        self.assertEqual(env["KL_FILTER"], "sharp")
        self.assertEqual(env["KL_ECO"], "1")
        self.assertEqual(env["KL_DEVICE"], "integrated")
        self.click(456, 145)
        self.assertEqual(self.w.page, "options")
        self.click(767, 145)
        self.assertEqual(self.w.page, "graphics")
        self.press(Qt.Key_Escape)
        self.assertEqual((self.w.page, self.w.index), ("home", 2))

    def test_internal_resolution_controls_and_launch(self):
        self.click(215, 499)
        self.press(Qt.Key_Tab)
        row = self.w.option_names.index("render_scale")
        for _ in range(row):
            self.press(Qt.Key_Down)
        self.assertEqual(self.w.index, row)
        for n in (1, 2, 3, 4, 1):
            self.assertEqual(self.w.option_text(row), f"{n}×")
            self.press(Qt.Key_Right)
        for n in (4, 1, 3, 2, 2):
            self.click(720 + 48 * (n - 1), 360)
            self.assertEqual(self.w.option_text(row), f"{n}×")
        with (
            patch("ps2launcher.gui.lunatea.RealBackend") as backend,
            patch("ps2launcher.gui.lunatea.Lab"),
        ):
            game = backend.return_value.get.return_value
            game.run.extra_env = {"KL_RENDER_SCALE": "4", "KL_LAB_RUN": "1"}
            self.w.make_lab()
            self.assertEqual(game.run.extra_env["KL_RENDER_SCALE"], "2")
            self.assertEqual(game.run.extra_env["KL_HEIGHT"], "720")
            self.assertIsNone(game.run.extra_env["KL_LAB_RUN"])

    def test_languages(self):
        for key, row in STRINGS.items():
            self.assertEqual(len(row), len(LANGUAGES), key)
            self.assertTrue(all(row), key)
        self.click(981, 682)
        self.assertEqual(self.w.language, "uk")
        self.assertEqual(self.w.t("play"), "Грати")
        self.click(215, 499)
        self.click(916, 567)
        self.assertEqual(self.w.language, "be")
        self.assertEqual(self.w.t("options"), "Налады")
        self.assertEqual(launch_env(self.w.settings)["KL_LANG"], "be")
        w2 = Lunatea(self.temp.path(), self.w.settings)
        self.assertEqual(w2.language, "be")
        w2.close()
        self.press(Qt.Key_Escape)
        self.press(Qt.Key_L)
        self.assertEqual(self.w.language, "en")
        self.assertEqual(self.w.t("play"), "Play")
        self.assertEqual(launch_env(self.w.settings)["KL_LANG"], "en")
        self.press(Qt.Key_L)
        self.assertEqual(self.w.language, "ru")

    def test_invalid_fallback(self):
        for k in ("language", "height", "device"):
            self.w.settings.setValue(k, "invalid")
        env = launch_env(self.w.settings)
        self.assertEqual(
            (env["KL_LANG"], env["KL_HEIGHT"], env["KL_DEVICE"]), ("ru", "720", "auto")
        )

    def test_cyrillic_shortcut(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent

        QApplication.sendEvent(
            self.w, QKeyEvent(QEvent.Type.KeyPress, ord("Д"), Qt.NoModifier, "д")
        )
        self.assertEqual(self.w.language, "uk")
