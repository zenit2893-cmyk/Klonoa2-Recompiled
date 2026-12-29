import ctypes as c
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QSettings, QTemporaryDir
    from PySide6.QtWidgets import QApplication
    from ps2launcher.gui.lunatea import LEVELS, Lunatea
    from ps2launcher.gui.lunatea_pad import K, Navigation, State, direction
except ImportError as exc:
    if exc.name != "PySide6":
        raise
    raise unittest.SkipTest("GUI extra required") from exc


class TestNavigation(unittest.TestCase):
    def test_axes(self):
        self.assertEqual(c.sizeof(State), 16)
        for hand in ("l", "r"):
            for axis, value, key in (
                ("x", -32768, K.Key_Left), ("x", 32767, K.Key_Right),
                ("y", -32768, K.Key_Down), ("y", 32767, K.Key_Up),
            ):
                self.assertEqual(direction(State(**{hand + axis: value}), None), key)
        self.assertIsNone(direction(State(rx=12000, ly=5000), None))
        self.assertEqual(direction(State(rx=22300, ly=20900), K.Key_Up), K.Key_Up)
        self.assertEqual(direction(State(ry=-32768, buttons=1), None), K.Key_Up)

    def test_edges(self):
        pad = Navigation()
        self.assertIsNone(pad.sample(State(buttons=0x1000), 0))
        self.assertIsNone(pad.sample(State(), .1))
        self.assertEqual(pad.sample(State(buttons=0x1000), .2), K.Key_Return)
        self.assertIsNone(pad.sample(State(buttons=0x1000), .8))
        self.assertEqual(pad.sample(State(buttons=0x2000), 1), K.Key_Escape)
        self.assertEqual(pad.sample(State(ly=24000), 2), K.Key_Up)
        self.assertIsNone(pad.sample(State(ly=20000), 2.2))
        self.assertEqual(pad.sample(State(ly=19000), 2.41), K.Key_Up)
        self.assertIsNone(pad.sample(State(ly=19000), 2.45))
        self.assertEqual(pad.sample(State(ly=19000), 2.55), K.Key_Up)
        self.assertIsNone(pad.sample(State(ly=9000), 2.8))


class TestLiveMenu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = QTemporaryDir()
        ini = QSettings(self.temp.path() + "/test.ini", QSettings.Format.IniFormat)
        self.w = Lunatea(self.temp.path(), ini)
        self.pad = self.w.gamepad
        self.pad.stop()
        self.w.show()
        self.addCleanup(self.w.close)
        self.w.isActiveWindow = Mock(return_value=True)
        self.state = State()

        def read(index, ptr):
            if index != 2 or self.state is None:
                return 1167
            c.memmove(ptr, c.byref(self.state), c.sizeof(State))
            return 0

        self.pad.read = read
        self.pad.poll()

    def send(self, **args):
        self.state = State(**args)
        self.pad.poll()

    def test_gamepad_navigation(self):
        self.send(ry=-20000)
        self.send(buttons=0x1000)
        self.assertEqual(self.w.page, "levels")
        self.send(ly=-24000)
        self.send(rx=-18000)
        with patch.object(self.w, "start") as launch:
            self.send(buttons=0x1000)
            self.send(buttons=0x1000)
            launch.assert_called_once_with(LEVELS[5])
        self.send(buttons=0x2000)
        self.assertEqual(self.w.page, "home")
        self.send(buttons=2)
        self.send(buttons=0x1000)
        self.assertEqual(self.w.page, "options")
        self.send(buttons=0x0100)
        self.assertEqual(self.w.page, "graphics")
        self.send(buttons=0x0200)
        self.assertEqual(self.w.page, "options")

    def test_reconnect_and_game_focus(self):
        self.state = None
        self.pad.poll()
        self.assertFalse(self.pad.slots)
        self.pad.scan_at = 0
        with patch.object(self.w, "start") as launch:
            self.send(buttons=0x1000)
            launch.assert_not_called()
            self.send()
            self.w.proc = Mock()
            self.send(buttons=0x1000)
            self.w.proc = None
            self.send(buttons=0x1000)
            launch.assert_not_called()
            self.send()
            self.w.isActiveWindow.return_value = False
            self.send(ry=-23000)
            self.assertEqual(self.w.index, 0)
            self.w.isActiveWindow.return_value = True
            self.send()
            self.send(buttons=0x1000)
            launch.assert_called_once_with()
