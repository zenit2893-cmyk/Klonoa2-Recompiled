"""Poll XInput for the active Lunatea menu without injecting system key events."""

from __future__ import annotations

import ctypes as c
import sys
import time

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

K = Qt.Key
DIRECTIONS = ((1, K.Key_Up), (2, K.Key_Down), (4, K.Key_Left), (8, K.Key_Right))
ACTIONS = ((0x2000, K.Key_Escape), (0x1000, K.Key_Return), (0x0300, K.Key_PageDown))
ARROWS = {key for _, key in DIRECTIONS}


class State(c.Structure):
    """XINPUT_STATE with its nested XINPUT_GAMEPAD fields laid out inline."""

    _fields_ = [
        ("packet", c.c_uint32),
        ("buttons", c.c_uint16),
        ("lt", c.c_uint8),
        ("rt", c.c_uint8),
        ("lx", c.c_int16),
        ("ly", c.c_int16),
        ("rx", c.c_int16),
        ("ry", c.c_int16),
    ]


def _reader():
    if sys.platform != "win32":
        return None
    for name in ("xinput1_4.dll", "xinput9_1_0.dll"):
        try:
            # LOAD_LIBRARY_SEARCH_SYSTEM32 keeps game folders out of the search path.
            read = c.WinDLL(name, winmode=0x800).XInputGetState
        except (OSError, AttributeError):
            continue
        read.argtypes = [c.c_uint32, c.POINTER(State)]
        read.restype = c.c_uint32
        return read
    return None


def direction(state, previous):
    for mask, key in DIRECTIONS:
        if state.buttons & mask:
            return key
    # Positive Y is up in XInput. Choose the most intentional of the two sticks.
    axes = (max(state.ly, state.ry), -min(state.ly, state.ry),
            -min(state.lx, state.rx), max(state.lx, state.rx))
    peak = max(axes)
    if previous in ARROWS:
        for i, (_, key) in enumerate(DIRECTIONS):
            if previous == key and axes[i] >= 10000 and peak - axes[i] < 4300:
                return key
    return DIRECTIONS[axes.index(peak)][1] if peak >= 16000 else None


class Navigation:
    """Require neutral after a connection, game exit or focus change."""

    def __init__(self):
        self.armed = False
        self.buttons = 0
        self.held = None
        self.repeat_at = 0.0

    def sample(self, state, now):
        move = direction(state, self.held)
        pressed = state.buttons & ~self.buttons
        self.buttons = state.buttons
        if not self.armed:
            self.armed = move is None and not any(self.buttons & mask for mask, _ in ACTIONS)
            return None
        for mask, key in ACTIONS:
            if pressed & mask:
                self.held = move
                self.repeat_at = now + .4
                return key
        if move != self.held:
            self.held = move
            self.repeat_at = now + .4
            return move
        if move is not None and now >= self.repeat_at:
            self.repeat_at = now + .13
            return move
        return None


class MenuPad(QTimer):
    def __init__(self, view):
        super().__init__(view)
        self.read = _reader()
        self.slots = {}
        self.scan_at = 0.0
        if self.read:
            self.timeout.connect(self.poll)
            self.start(20)

    def poll(self):
        view = self.parent()
        if (view.busy or view.proc is not None or not view.isVisible() or view.isMinimized()
                or not view.isActiveWindow() or QApplication.activeModalWidget() is not None):
            self.slots.clear()
            self.scan_at = 0.0
            return
        now = time.monotonic()
        # Absent slots are costly on some Windows drivers. Probe them at 1 Hz.
        scan = now >= self.scan_at
        if scan:
            self.scan_at = now + 1
        for index in range(4):
            if not scan and index not in self.slots:
                continue
            state = State()
            if self.read(index, c.byref(state)):
                self.slots.pop(index, None)
                continue
            if index not in self.slots:
                self.slots[index] = Navigation()
            key = self.slots[index].sample(state, now)
            if key is not None:
                # The menu's existing keyboard handler owns all navigation and launches.
                view.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
                return
