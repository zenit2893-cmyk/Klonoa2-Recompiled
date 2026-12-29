"""Klonoa 2 PAL front end. All launch paths use the existing Dev project."""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

from PySide6.QtCore import QLocale, QLockFile, QPointF, QRectF, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from ..developer import Lab
from ..devgamemenu import names as vision_names
from ..devmenuitems import ITEMS
from ..kl_profile import LEVELS
from .backend import RealBackend
from .lunatea_pad import MenuPad
from .lunatea_settings import (
    CHOICES,
    GENERAL,
    LANGUAGES,
    VIDEO,
    choice,
    launch_env,
    preferences,
    translate,
)

SERIAL = "SCES_503.54"
INK = "#082155"
GOLD = "#ffcf3b"
BEIGE = "#fff3c8"
K = Qt.Key
NOP = Qt.PenStyle.NoPen
NOB = Qt.BrushStyle.NoBrush
MENU = ("play", "levels", "options", "keys")
KEYS = (
    ("←  ↑  ↓  →", "move"),
    ("X", "jump"),
    ("Z", "ring"),
    ("C", "cancel"),
    ("Enter", "start"),
    ("Tab", "select"),
    ("F11", "toggle"),
    ("Alt + F4", "quit"),
)
SETTINGS_PAGES = ("options", "graphics")


def gradient(y, h, *colors):
    g = QLinearGradient(0, y, 0, y + h)
    for i, c in enumerate(colors):
        g.setColorAt(i / (len(colors) - 1), QColor(c))
    return QBrush(g)


def poly(*xy):
    return QPolygonF([QPointF(x, y) for x, y in xy])


def pen(c, w=1.0):
    return QPen(
        QColor(c), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
    )


def caption(p, x, y, s, size, color="white", outline=INK, width=0, bold=True):
    font = QFont("Segoe UI")
    font.setWeight(QFont.Weight.Black if bold else QFont.Weight.DemiBold)
    font.setPixelSize(size)
    path = QPainterPath()
    path.addText(0, 0, font, s)
    box = path.boundingRect()
    factor = min(1.0, width / max(box.width(), 1.0)) if width else 1.0
    p.save()
    p.translate(x, y)
    p.scale(factor, factor)
    p.translate(-box.center())
    if outline:
        p.setPen(pen(outline, max(2, size * 0.12)))
        p.setBrush(QColor(outline))
        p.drawPath(path)
    p.fillPath(path, QBrush(QColor(color)))
    p.restore()


def jewel(p, x, y, r):
    p.save()
    p.translate(x, y)
    p.scale(r, r)
    p.setBrush(QColor("#00ba94"))
    p.setPen(pen("#fff9d6", 0.13))
    p.drawPolygon(poly((0, -1), (0.64, -0.08), (0, 1), (-0.64, 0.08)))
    p.setPen(NOP)
    p.setBrush(QColor("#a3ffb2"))
    p.drawPolygon(poly((0, -1), (0.24, -0.1), (-0.64, 0.08)))
    p.setBrush(QColor("#087585"))
    p.drawPolygon(poly((0.24, -0.1), (0.64, -0.08), (0, 1)))
    p.restore()


def sparkle(p, x, y, r):
    p.save()
    p.translate(x, y)
    p.scale(r, r)
    p.setPen(NOP)
    p.setBrush(QColor("#fffde0"))
    p.drawPolygon(
        poly(
            (0, -1),
            (0.14, -0.16),
            (0.83, 0),
            (0.14, 0.16),
            (0, 1),
            (-0.14, 0.16),
            (-0.83, 0),
            (-0.14, -0.16),
        )
    )
    p.restore()


def emblem(p, idx):
    p.setPen(pen(INK, 2.4))
    p.setBrush(gradient(-14, 28, "#ffffed", "#ffdd5e", "#f98f15"))
    if idx == 0:
        p.drawPolygon(poly((-8, -14), (14, 0), (-8, 14)))
    elif idx == 1:
        p.drawPolygon(
            poly((-16, -10), (-5, -14), (5, -9), (16, -13), (16, 10), (5, 14), (-5, 9), (-16, 13))
        )
        p.setPen(pen("#ac6524", 1.7))
        p.drawLine(-5, -12, -5, 9)
        p.drawLine(5, -9, 5, 12)
        jewel(p, 4, -3, 9)
    elif idx == 2:
        gear = []
        for i in range(32):
            a = math.pi * (i - 0.5) / 16
            r = 16 if i % 4 < 2 else 11.6
            gear.append((r * math.cos(a), r * math.sin(a)))
        p.drawPolygon(poly(*gear))
        p.setBrush(QColor("#145399"))
        p.drawEllipse(QPointF(), 5, 5)
    else:
        body = QPainterPath()
        body.moveTo(-17, 5)
        body.cubicTo(-16, -15, -9, -10, 0, -10)
        body.cubicTo(9, -10, 16, -15, 17, 5)
        body.cubicTo(18, 19, 9, 10, 6, 6)
        body.lineTo(-6, 6)
        body.cubicTo(-9, 10, -18, 19, -17, 5)
        p.drawPath(body)
        p.setPen(pen(INK, 3))
        p.drawLine(-11, -2, -4, -2)
        p.drawLine(-7, -5, -7, 2)
        p.setPen(NOP)
        for x, y, c in [(7, 0, "#2758a5"), (11, -4, "#e83841")]:
            p.setBrush(QColor(c))
            p.drawEllipse(QPointF(x, y), 2.3, 2.3)


def ribbon(p, rect, idx, title, active, pressed):
    p.save()
    p.translate(rect.center())
    if pressed:
        p.translate(0, 3)
    if active:
        p.scale(1.055, 1.055)
    w = rect.width() / 2

    def shape(d):
        edge = w - d
        h = 28 - d
        q = QPainterPath()
        q.moveTo(-edge + 27, -h)
        q.lineTo(edge - 24, -h)
        q.quadTo(edge - 7, -h, edge, 0)
        q.quadTo(edge - 7, h, edge - 24, h)
        q.lineTo(-edge + 27, h)
        q.closeSubpath()
        return q

    p.setPen(NOP)
    p.translate(0, 5)
    p.fillPath(shape(-2), QColor("#70312469"))
    p.translate(0, -5)
    p.setPen(pen(INK, 3))
    p.setBrush(gradient(-28, 56, "#fffde6", "#faad18", "#fff8a0"))
    p.drawPath(shape(0))
    p.setPen(pen("#a45210" if active else "#11346d", 1.6))
    p.setBrush(
        gradient(
            -25,
            50,
            *(("#fffaac", "#ffde44", "#ffa427") if active else ("#3487e4", "#1956bd", "#102c7a")),
        )
    )
    p.drawPath(shape(3.5))
    p.setPen(pen("#c9ffffff" if active else "#65bdf6", 1.6))
    p.drawLine(QPointF(-w + 35, -21), QPointF(w - 26, -21))
    p.save()
    p.translate(-w + 26, 0)
    p.setPen(pen(INK, 3))
    p.setBrush(gradient(-32, 64, "#fff8ad", "#fcad14", "#fff687"))
    p.drawEllipse(QPointF(), 32, 32)
    p.setPen(pen("#b56416", 2))
    p.setBrush(gradient(-27, 54, "#2b8fe5", "#12266f"))
    p.drawEllipse(QPointF(), 26.5, 26.5)
    emblem(p, idx)
    p.restore()
    caption(
        p,
        12,
        -1,
        title,
        29 if active else 27,
        INK if active else "white",
        "#fff1a7" if active else INK,
        w * 2 - 112,
    )
    if active:
        jewel(p, w - 25, 0, 13)
        sparkle(p, w - 14, -17, 8)
    else:
        p.setPen(NOP)
        p.setBrush(QColor("#77bafa"))
        p.drawPolygon(poly((w - 31, -6), (w - 24, 0), (w - 31, 6)))
    p.restore()


def app_icon():
    pix = QPixmap(128, 128)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(64, 68)
    p.rotate(-23)
    for r, c in [(54, INK), (49, "#ffab0c"), (45, "#fff387"), (36, "#ec8200"), (32, INK)]:
        p.setPen(NOP)
        p.setBrush(QColor(c))
        p.drawEllipse(QPointF(), r, r)
    jewel(p, 0, -13, 36)
    sparkle(p, 28, -27, 15)
    p.end()
    return QIcon(pix)


class Lunatea(QWidget):
    finished = Signal()

    def try_lock(self):
        self.lock = QLockFile(str(self.root / "launcher-games" / SERIAL / "lunatea.lock"))
        self.lock.setStaleLockTime(0)
        if self.lock.tryLock(0):
            return True
        QMessageBox.warning(self, "Klonoa 2", self.t("locked"))
        return False

    def closeEvent(self, event):
        if hasattr(self, "lock"):
            self.lock.unlock()
        self.finished.emit()
        super().closeEvent(event)

    def __init__(self, root, settings=None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.root = Path(root)
        self.setWindowIcon(app_icon())
        self.setMouseTracking(True)
        self.setMinimumSize(720, 405)
        bounds = QApplication.primaryScreen().availableGeometry()
        w = min(1280, bounds.width() - 50, (bounds.height() - 40) * 16 // 9)
        self.resize(w, w * 9 // 16)
        self.move(bounds.center() - self.rect().center())
        self.settings = settings or QSettings("PS2RecompLauncher", "Lunatea")
        self.opts = preferences(self.settings)
        self.language = choice(self.settings, "language")
        self.setLocale(QLocale(self.language))
        self.setWindowTitle(f"Klonoa 2  •  {self.subtitle}")
        self.cover = QPixmap(str(Path(__file__).with_name("lunatea.png")))
        if self.cover.isNull():
            raise RuntimeError(self.t("missing"))
        self.tiles = {}
        self.level_names = {}
        self.page = "home"
        self.index = 0
        self.last = 0
        self.hover = self.down = None
        self.actions = {}
        self.proc = None
        self.opening = False
        self.busy = False
        self.clock = QTimer(self)
        self.clock.setInterval(45)
        self.clock.timeout.connect(self.animate)
        self.clock.start()
        self.watch = QTimer(self)
        self.watch.setInterval(500)
        self.watch.timeout.connect(self.poll)
        self.watch.start()
        self.gamepad = MenuPad(self)

    @property
    def scale(self):
        return min(self.width() / 1280, self.height() / 720)

    def t(self, key: str) -> str:
        return translate(self.language, key)

    def confirm_restart(self, zone):
        question = QMessageBox(
            QMessageBox.Icon.Question,
            self.t("transition"),
            self.t("confirm").format(zone=zone),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            self,
        )
        question.button(QMessageBox.StandardButton.Yes).setText(self.t("yes"))
        question.button(QMessageBox.StandardButton.No).setText(self.t("no"))
        question.setDefaultButton(QMessageBox.StandardButton.No)
        return question.exec() == QMessageBox.StandardButton.Yes

    def animate(self):
        if (
            self.opts[3]
            and self.page == "home"
            and not self.proc
            and self.isActiveWindow()
            and not self.isMinimized()
        ):
            self.update()

    def poll(self):
        if self.proc and not self.busy:
            code = self.proc.poll()
            if code is not None:
                log = self.proc.log_file
                self.proc = None
                if self.opening:
                    self.showNormal() if not self.wasFull else self.showFullScreen()
                    self.opening = False
                self.update()
                if code:
                    QMessageBox.warning(self, self.t("ended"), f"{self.t('code')} {code}\n{log}")

    def make_lab(self):
        backend = RealBackend(self.root)
        backend.refresh()
        game = backend.get(SERIAL)
        lab = Lab(game, backend.toolchain)
        if not lab.pal:
            raise RuntimeError(self.t("pal"))
        env = dict(game.run.extra_env)
        env.update(launch_env(self.settings, self.opts))
        env.update(
            KL_LAB_CAPTURE=None,
            KL_PAL_CHECK=None,
            KL_LAB_RUN=None,
            KL_EE_PROFILE=None,
            KL_FRAME_PROFILE=None,
        )
        game.run.extra_env = env
        return lab

    def start(self, zone=0):
        if self.busy:
            return
        self.poll()
        if self.proc and not zone:
            self.editor()
            return
        self.busy = True
        self.repaint()
        try:
            if self.proc and not self.confirm_restart(zone):
                return
            lab = self.make_lab()
            if not lab.built():
                raise RuntimeError(self.t("build"))
            self.proc = lab.restart(self.proc, zone) if self.proc else lab.start(zone)
            self.proc.is_dev_session = True
            self.wasFull = self.isFullScreen()
            self.opening = True
            self.showMinimized()
        except Exception as exc:
            QMessageBox.warning(self, self.t("starting"), str(exc))
        finally:
            self.busy = False
            self.update()

    def editor(self):
        from .developer import DeveloperDialog
        from .style import DARK_STYLE

        self.busy = True
        try:
            dialog = DeveloperDialog(self.make_lab(), self, self.proc)
            dialog.setStyleSheet(DARK_STYLE)
            dialog.exec()
            self.proc = dialog.proc if dialog.running() else None
            if self.proc is None:
                self.opening = False
            dialog.deleteLater()
        except Exception as exc:
            QMessageBox.warning(self, self.t("editor"), str(exc))
        finally:
            self.busy = False
            self.update()

    def show_page(self, name, idx=0):
        self.page = name
        self.index = idx
        self.hover = self.down = None
        self.actions.clear()
        if name == "levels":
            self.level_names = vision_names(self.root, self.language)
        if name == "levels" and not self.tiles:
            folder = self.root / "launcher-games" / SERIAL / "developer" / "visions"
            for z in LEVELS:
                image = folder / f"wide-{z:04X}.png"
                if not image.is_file():
                    image = folder / f"{z:04X}.png"
                self.tiles[z] = QPixmap(str(image))
        self.update()

    def back(self):
        idx = {"levels": 1, "options": 2, "graphics": 2, "keys": 3}
        if self.page in idx:
            self.show_page("home", idx[self.page])
        elif self.isFullScreen():
            self.showNormal()
        else:
            self.close()

    @property
    def option_names(self):
        return VIDEO if self.page == "graphics" else GENERAL

    def cycle(self, name, direction):
        choices = CHOICES[name]
        index = choices.index(choice(self.settings, name))
        self.set_choice(name, choices[(index + direction) % len(choices)])

    def set_choice(self, name, value):
        self.settings.setValue(name, int(value) if name == "render_scale" else value)
        if name == "language":
            self.language = value
            if self.page == "levels":
                self.level_names = vision_names(self.root, value)
            self.setLocale(QLocale(value))
            self.setWindowTitle(f"Klonoa 2  •  {self.subtitle}")
        self.update()

    def adjust(self, direction):
        i = self.index
        name = self.option_names[i]
        if name in CHOICES:
            self.cycle(name, direction)
            return
        if name == "volume":
            self.opts[i] = min(100, max(0, self.opts[i] + 5 * direction))
        else:
            self.opts[i] = not self.opts[i]
        self.settings.setValue(name, self.opts[i])
        self.update()

    def option_text(self, i):
        name = self.option_names[i]
        if name == "language":
            return LANGUAGES[self.language]
        if name == "volume":
            return f"{self.opts[i]} %"
        if name == "fullscreen":
            return self.t("full" if self.opts[i] else "window")
        if name in CHOICES:
            value = choice(self.settings, name)
            if name == "aspect":
                return value
            if name == "render_scale":
                return value + "×"
            if name == "height" and value != "system":
                return "2160p · 4K" if value == "2160" else value + "p"
            return self.t(value)
        return self.t("on" if self.opts[i] else "off")

    def switch_tab(self):
        self.show_page("options" if self.page == "graphics" else "graphics")

    def activate(self, item):
        if self.busy or item is None:
            return
        if item == "exit":
            self.close()
        elif item == "mini":
            self.showMinimized()
        elif item == "full":
            self.showNormal() if self.isFullScreen() else self.showFullScreen()
        elif item == "back":
            self.back()
        elif item == "edit":
            self.editor()
        elif item == "language":
            self.cycle("language", 1)
        elif item == "tab":
            self.switch_tab()
        elif item in SETTINGS_PAGES:
            self.show_page(item)
        elif isinstance(item, tuple):
            self.index, action = item
            if isinstance(action, str):
                self.set_choice(self.option_names[self.index], action)
            else:
                self.adjust(action)
        elif self.page == "home":
            if item == 0:
                self.start()
            elif item == 1:
                self.show_page("levels", self.last)
            else:
                self.show_page("options" if item == 2 else "keys")
        elif self.page == "levels":
            self.last = item
            self.start(LEVELS[item])
        elif self.page in SETTINGS_PAGES:
            self.index = item
            self.adjust(1)
        elif self.page == "keys":
            self.back()

    def hit(self, event):
        q = QPointF(event.position().x() * 1280 / self.width(),
                    event.position().y() * 720 / self.height())
        return next((k for k, r in reversed(self.actions.items()) if r.contains(q)), None)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.down = self.hit(e)
            if self.down is None and not self.isFullScreen():
                self.windowHandle().startSystemMove()
            self.update()

    def mouseMoveEvent(self, e):
        self.hover = self.hit(e)
        if isinstance(self.hover, int):
            self.index = self.hover
        elif isinstance(self.hover, tuple):
            self.index = self.hover[0]
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if self.hover is not None
            else Qt.CursorShape.ArrowCursor
        )
        self.update()

    def mouseReleaseEvent(self, e):
        key = self.down
        self.down = None
        if e.button() == Qt.MouseButton.LeftButton and key == self.hit(e):
            self.activate(key)
        self.update()

    def keyPressEvent(self, e):
        k = e.key()
        if k == K.Key_Escape:
            self.back()
        elif k == K.Key_F11:
            self.activate("full")
        elif k == K.Key_F9 and not e.isAutoRepeat():
            self.activate("edit")
        # L occupies the Д key on the Russian, Ukrainian and Belarusian layouts.
        elif (
            self.page == "home"
            and not e.isAutoRepeat()
            and (k == K.Key_L or e.text().casefold() == "д")
        ):
            self.activate("language")
        elif (
            k in (K.Key_Tab, K.Key_Backtab, K.Key_PageUp, K.Key_PageDown)
            and self.page in SETTINGS_PAGES
        ):
            self.switch_tab()
        elif k in (K.Key_Return, K.Key_Enter, K.Key_Space):
            if not e.isAutoRepeat():
                self.activate(self.index)
        elif k in (K.Key_Up, K.Key_Down, K.Key_Left, K.Key_Right, K.Key_Tab):
            d = -1 if k in (K.Key_Left, K.Key_Up) else 1
            horiz = k in (K.Key_Left, K.Key_Right)
            if self.page in SETTINGS_PAGES:
                if horiz:
                    self.adjust(d)
                else:
                    self.index = (self.index + d) % len(self.option_names)
            elif self.page == "levels":
                self.index = (self.index + d * (6 if k in (K.Key_Up, K.Key_Down) else 1)) % len(
                    LEVELS
                )
            elif self.page != "keys":
                self.index = (self.index + d) % 4
            self.hover = None
            self.update()
        else:
            super().keyPressEvent(e)

    @property
    def subtitle(self):
        if self.language == "en":
            return "Lunatea's Veil"
        return ITEMS[0xC5][tuple(LANGUAGES).index(self.language)]

    def draw_subtitle(self, p):
        # The ribbon and lettering use the same coordinate system as the cover.
        p.save()
        band = QPainterPath(QPointF(108, 192))
        band.cubicTo(186, 154, 374, 207, 459, 183)
        band.cubicTo(455, 194, 458, 213, 471, 231)
        band.cubicTo(413, 274, 225, 199, 124, 242)
        band.cubicTo(123, 221, 117, 203, 108, 192)
        p.setPen(pen("#061239", 7))
        p.setBrush(gradient(180, 65, "#10377e", "#032573", "#02134a"))
        p.drawPath(band)
        p.setPen(pen("#f2a22c", 3.0))
        p.drawPath(band)
        f = QFont("Georgia")
        f.setWeight(QFont.Weight.Bold)
        f.setPixelSize(36)
        curve = QPainterPath(QPointF(138, 222))
        curve.cubicTo(218, 201, 356, 239, 440, 231)
        text = self.subtitle
        p.setFont(f)
        widths = [p.fontMetrics().horizontalAdvance(c) for c in text]
        scale = min(1.08, curve.length() / sum(widths))
        pos = (curve.length() - sum(widths) * scale) / 2
        for c, width in zip(text, widths, strict=True):
            mid = curve.percentAtLength(pos + width * scale / 2)
            pos += width * scale
            if c.isspace():
                continue
            p.save()
            p.translate(curve.pointAtPercent(mid))
            p.rotate(-curve.angleAtPercent(mid))
            p.scale(scale, 1)
            path = QPainterPath()
            path.addText(-width / 2, 0, f, c)
            p.setPen(pen("#020b2a", 3.5))
            p.setBrush(gradient(-29, 32, "#ffffff", "#fff4d0", "#ffd674"))
            p.drawPath(path)
            p.fillPath(path, p.brush())
            p.restore()
        p.restore()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.fillRect(self.rect(), QColor("#041739"))
            p.setRenderHints(
                QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
            )
            p.scale(self.width() / 1280, self.height() / 720)
            screen = QRectF(0, 0, 1280, 720)
            p.setClipRect(screen)
            p.drawPixmap(screen, self.cover, QRectF(self.cover.rect()))
            # The artwork already carries the English title on its ribbon.
            if self.language != "en":
                self.draw_subtitle(p)
            self.actions = {}
            if self.page == "home":
                self.home(p)
            else:
                p.fillRect(screen, QColor("#a4041e52"))
                self.panel(p)
            self.footer(p)
            self.chrome(p)
        finally:
            p.end()

    def home(self, p):
        if self.opts[3]:
            for i, (x, y) in enumerate(
                [
                    (412, 38),
                    (751, 56),
                    (619, 128),
                    (969, 98),
                    (671, 419),
                    (562, 217),
                    (893, 481),
                    (312, 106),
                ]
            ):
                r = max(0, math.cos(time.monotonic() * 2.9 + 1.79 * i)) * 10
                if r > 0.2:
                    sparkle(p, x, y, r)
        for i, name in enumerate(MENU):
            s = self.t(name)
            if i == 0 and self.proc:
                s = self.t("debug")
            if i == 0 and self.busy:
                s = self.t("loading")
            self.actions[i] = r = QRectF(90, 302 + i * 79, 368, 62)
            ribbon(p, r, i, s, i == self.index, self.down == i)

    def chrome(self, p):
        for i, key in enumerate(("mini", "full", "exit")):
            x = 1150 + 46 * i
            self.actions[key] = QRectF(x - 20, 12, 40, 40)
            p.setPen(pen("#fff6c1", 1.8))
            p.setBrush(
                QColor(("#dc3747" if i == 2 else "#226fc6") if self.hover == key else "#ce0b326f")
            )
            p.drawEllipse(QPointF(x, 32), 17, 17)
            p.setPen(pen("#fffff8", 2.4))
            if i == 0:
                p.drawLine(x - 6, 36, x + 6, 36)
            elif i == 1:
                p.setBrush(NOB)
                p.drawRoundedRect(QRectF(x - 6, 26, 12, 12), 2, 2)
            else:
                p.drawLine(x - 5, 27, x + 5, 37)
                p.drawLine(x - 5, 37, x + 5, 27)

    def footer(self, p):
        p.fillRect(
            QRectF(0, 618, 1280, 102), gradient(618, 102, "#00002160", "#62001f59", "#e0061742")
        )

        def key(x, w, txt, name, tw, action=None):
            hot = action is not None and self.hover == action
            if action:
                self.actions[action] = QRectF(x - 6, 656, w + tw + 26, 53)
            p.setPen(pen(GOLD if hot else "#adcff6", 1.3))
            p.setBrush(QColor("#c006285b"))
            p.drawRoundedRect(QRectF(x, 669, w, 27), 7, 7)
            caption(p, x + w * 0.5, 682, txt, 15, GOLD if hot else "white", None)
            caption(p, x + w + 11 + tw / 2, 682, name, 17, GOLD if hot else "white", INK, tw, False)

        if self.page == "home":
            key(37, 54, "↑  ↓", self.t("pick"), 56)
            key(184, 62, "Enter", self.t("open"), 79)
            key(896, 38, "L", LANGUAGES[self.language], 104, "language")
        else:
            key(38, 49, "Esc", self.t("back"), 52, "back")
            if self.page == "levels":
                caption(
                    p,
                    640,
                    682,
                    self.t("skip"),
                    17,
                    BEIGE,
                    INK,
                    660,
                    False,
                )
                key(1080, 64, "Enter", self.t("launch"), 92)
            if self.page in SETTINGS_PAGES:
                key(192, 49, "Tab", self.t("tab"), 72, "tab")
                caption(
                    p,
                    694,
                    682,
                    self.t("saved"),
                    17,
                    BEIGE,
                    INK,
                    625,
                    False,
                )
                key(1050, 54, "←  →", self.t("change"), 95)

    def panel(self, p):
        wide = self.page == "levels"
        title = self.t("options" if self.page == "graphics" else self.page)
        half = 576 if wide else 365
        for d, c, b in [(6, INK, INK), (3, "#ffe589", "#fcba30"), (0, "#855427", "#102f70")]:
            p.setPen(pen(c, 2))
            p.setBrush(QColor(b))
            p.drawRoundedRect(QRectF(640 - half - d, 79 - d, 2 * (half + d), 550 + 2 * d), 28, 28)
        p.setPen(pen("#4887cf", 2))
        p.setBrush(gradient(85, 540, "#21569b", "#113a84", "#0c2559"))
        p.drawRoundedRect(QRectF(647 - half, 86, 2 * half - 14, 536), 22, 22)
        p.setPen(pen(INK, 4))
        p.setBrush(gradient(37, 62, "#fffcad", "#ffce24", "#ee8921"))
        p.drawPolygon(poly((427, 40), (853, 40), (835, 71), (853, 102), (427, 102), (445, 71)))
        caption(p, 640, 69, title, 33, INK, "#fff09f", 291)
        for x in (471, 809):
            jewel(p, x, 70, 15)
        if wide:
            for i, z in enumerate(LEVELS):
                x, y = 93 + (i % 6) * 185, 122 + (i // 6) * 123
                r = QRectF(x, y, 169, 109)
                self.actions[i] = r
                tile = self.tiles[z]
                p.save()
                path = QPainterPath()
                path.addRoundedRect(r, 12, 12)
                p.setClipPath(path)
                p.fillRect(r, QColor("#164586"))
                if not tile.isNull():
                    w, h = tile.width(), tile.height()
                    # Preserve aspect on both new widescreen previews and old 4:3 captures.
                    src_w = min(w * 0.92, h * 0.90 * r.width() / r.height())
                    src_h = src_w * r.height() / r.width()
                    p.drawPixmap(r, tile, QRectF((w - src_w) / 2, (h - src_h) / 2, src_w, src_h))
                else:
                    p.fillRect(r, gradient(y, 109, "#2064be", "#153778", "#0f2253"))
                    jewel(p, x + 84, y + 35, 26)
                    sparkle(p, x + 120, y + 29, 8)
                    sparkle(p, x + 50, y + 47, 5)
                p.fillRect(r, gradient(y + 36, 73, "#0005194b", "#ff061844"))
                p.restore()
                chosen = i == self.index
                p.setPen(pen("#ffdf51" if chosen else "#75b5e3", 4 if chosen else 1.4))
                p.setBrush(NOB)
                p.drawPath(path)
                name = self.level_names.get(z >> 8)
                if name:
                    p.setPen(pen("#ffd94b" if chosen else "#badfff", 1.1))
                    p.setBrush(QColor("#e1082356"))
                    p.drawRoundedRect(QRectF(x + 7, y + 6, 53, 22), 6, 6)
                    caption(p, x + 33, y + 17, f"{z:04X}", 14, GOLD if chosen else "white", None)
                if chosen:
                    jewel(p, x + 150, y + 18, 12)
                label = name or f"{self.t('zone')} {z:04X}"
                color = GOLD if chosen else "white"
                if len(label) > 18 and " " in label:
                    # Preserve readable lettering for the long PAL boss titles.
                    breaks = [i for i, c in enumerate(label) if c == " "]
                    if self.language == "en" and " the " in label:
                        breaks = [label.index(" the ")]
                    split = min(breaks, key=lambda i: abs(2 * i - len(label)))
                    caption(p, x + 84, y + 76, label[:split], 15, color, INK, 151)
                    caption(p, x + 84, y + 94, label[split + 1 :], 15, color, INK, 151)
                else:
                    caption(p, x + 84, y + 88, label, 17, color, INK, 151)
            return
        if self.page == "keys":
            for i, (k, desc) in enumerate(KEYS):
                y = 153 + i * 60
                p.setPen(pen("#80c6ff", 1.3))
                p.setBrush(QColor("#0c245d"))
                p.drawRoundedRect(QRectF(370, y - 20, 144, 40), 10, 10)
                caption(p, 442, y, k, 21, BEIGE)
                caption(p, 751, y, self.t(desc), 23, "white", INK, 345, False)
            return
        for j, page in enumerate(SETTINGS_PAGES):
            active = self.page == page
            x = 321 + 326 * j
            self.actions[page] = r = QRectF(x, 120, 312, 51)
            p.setPen(pen(GOLD if active else "#89c5ff", 2))
            p.setBrush(
                gradient(120, 51, "#fff39c", "#ffc73c")
                if active
                else QColor("#174386" if self.hover == page else "#0a2863")
            )
            p.drawRoundedRect(r, 14, 14)
            caption(
                p,
                x + 156,
                144,
                self.t("general" if j == 0 else "graphics"),
                23,
                INK if active else "white",
                None if active else INK,
            )
            if active:
                jewel(p, x + 28, 145, 12)
        first, step, h = (216, 72, 60) if self.page == "graphics" else (223, 86, 68)
        for i, name in enumerate(self.option_names):
            chosen = i == self.index
            y = first + step * i
            self.actions[i] = r = QRectF(321, y - h / 2, 638, h)
            p.setPen(pen(GOLD if chosen else "#538bca", 3 if chosen else 1.3))
            p.setBrush(QColor("#1459b4" if chosen else "#102f6c"))
            p.drawRoundedRect(r, 16, 16)
            caption(p, 477, y, self.t(name), 24, "white", INK, 288)
            if name == "render_scale":
                self.draw_render_scales(p, i, y)
            else:
                caption(p, 792, y, self.option_text(i), 23, BEIGE, INK, 193)
            for x, side in [(662, -1), (922, 1)]:
                self.actions[(i, side)] = QRectF(x - 32, r.top() + 1, 64, h - 2)
                p.setPen(pen(INK, 2))
                p.setBrush(QColor(GOLD if chosen else "#99cefb"))
                p.drawPolygon(
                    poly((x - 6 * side, y - 11), (x + 7 * side, y), (x - 6 * side, y + 11))
                )

    def draw_render_scales(self, p, row, y):
        selected = choice(self.settings, "render_scale")
        for j, value in enumerate(CHOICES["render_scale"]):
            x = 720 + 48 * j
            active = selected == value
            # String actions select a value directly. Integer actions stay relative arrows.
            action = (row, value)
            self.actions[action] = QRectF(x - 24, y - 24, 48, 48)
            p.setPen(pen(GOLD if active or self.hover == action else "#76afea", 1.5))
            p.setBrush(
                gradient(y - 18, 36, "#fff39c", "#ffc73c")
                if active
                else QColor("#174386" if self.hover == action else "#0a2863")
            )
            p.drawRoundedRect(QRectF(x - 21, y - 18, 42, 36), 9, 9)
            caption(p, x, y, value + "×", 21, INK if active else BEIGE, None)


def main():
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    QLocale.setDefault(QLocale(choice(QSettings("PS2RecompLauncher", "Lunatea"), "language")))
    root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[3]
    window = Lunatea(root)
    if not window.try_lock():
        return 1
    window.showFullScreen() if window.opts[0] else window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
