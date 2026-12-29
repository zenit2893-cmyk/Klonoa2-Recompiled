from __future__ import annotations

import os
import re
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QRect, QSettings, Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSplitter,
    QTableWidget, QTableWidgetItem, QTabWidget, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QStyledItemDelegate, QStyle, QStyleOptionViewItem,
)

from ..models import LauncherError
from .backend import (
    CancelControl, RealBackend, default_root, describe_error, enum_value,
    is_cancel_error, project_region, project_status, project_title,
)
from .dialogs import CheckBox, ComboBox, ConsentDialog, RunSettingsDialog
from .style import DARK_STYLE
from .worker import Worker

STEP_NAMES = {
    "ownership": "Проверка прав и образа",
    "verify": "Проверка образа",
    "extract": "Извлечение образа",
    "disc": "Извлечение образа",
    "analyze": "Анализ исполняемого файла",
    "analysis": "Анализ исполняемого файла",
    "analyzer": "Анализ исполняемого файла",
    "config": "Создание конфигурации",
    "configure": "Создание конфигурации",
    "generate_config": "Создание конфигурации",
    "recompile": "Статическая рекомпиляция",
    "transpile": "Статическая рекомпиляция",
    "generate": "Создание конфигурации",
    "cmake": "Настройка сборки",
    "build": "Сборка нативного приложения",
    "compile": "Сборка нативного приложения",
    "learn": "Поиск недостающих точек входа",
    "learning": "Поиск недостающих точек входа",
    "run": "Запуск игры",
    "play": "Запуск игры",
    "toolchain": "Проверка инструментов",
    "add": "Добавление игры",
}
STEP_STATES = {
    "pending": ("○", "ожидает", "#929db0"),
    "running": ("●", "выполняется", "#91a7ff"),
    "ok": ("✓", "готово", "#62d6a5"),
    "failed": ("✕", "ошибка", "#ff8e98"),
    "skipped": ("–", "пропущено", "#929db0"),
    "cancelled": ("■", "отменено", "#f2c46d"),
}
STATUS_COLORS = {
    "извлечено": "#aab6ca",
    "сконфигурировано": "#f2c46d",
    "собрано": "#62d6a5",
    "запускается": "#91a7ff",
}
ANSI = re.compile(chr(27) + r"\[[0-?]*[ -/]*[@-~]")


def clean_text(text) -> str:
    return ANSI.sub("", str(text)).replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10))


def label(text="", name=None, wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def button(text, slot, name=None, tip=None):
    w = QPushButton(text)
    if name:
        w.setObjectName(name)
    if tip:
        w.setToolTip(tip)
    w.clicked.connect(slot)
    return w


def card():
    f = QFrame()
    f.setObjectName("card")
    layout = QVBoxLayout(f)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    return f, layout


def normalize_path(text: str) -> Path:
    return Path(os.path.abspath(os.path.expanduser(text.strip())))


class GameDelegate(QStyledItemDelegate):
    """Two-line game cell: readable title with its serial underneath."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        title = opt.text
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        serial = str(index.data(Qt.ItemDataRole.UserRole) or "")
        rect = option.rect.adjusted(10, 4, -6, -4)
        painter.save()
        font = QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#f0f3fa"))
        top = QRect(rect.left(), rect.top(), rect.width(), rect.height() // 2 + 1)
        painter.drawText(top, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, top.width()))
        font.setBold(False)
        font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
        painter.setFont(font)
        painter.setPen(QColor("#a7b3c8"))
        bottom = QRect(rect.left(), top.bottom() + 1, rect.width(), rect.bottom() - top.bottom())
        painter.drawText(bottom, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, serial)
        painter.restore()


class _Binding(QObject):
    def __init__(self, window, worker, success, failure, wants_progress):
        super().__init__(window)
        self.window = window
        self.worker = worker
        self.success = success
        self.failure = failure
        worker.finished.connect(self.finished, Qt.ConnectionType.QueuedConnection)
        if wants_progress:
            worker.progress.connect(self.progress, Qt.ConnectionType.QueuedConnection)

    @Slot(str, object, str)
    def progress(self, step, fraction, line):
        self.window.handle_progress(step, fraction, line)

    @Slot()
    def finished(self):
        w = self.worker
        w.wait()
        self.window._workers.discard(self)
        outcome = w.outcome
        try:
            if outcome.error is not None:
                if self.failure:
                    self.failure(outcome)
                elif not self.window._closing:
                    self.window.show_error(describe_error(outcome.error))
            elif self.success:
                self.success(outcome.value)
        except Exception as exc:
            self.window.show_error(describe_error(exc))
        finally:
            w.deleteLater()
            self.deleteLater()
            if self.window._closing:
                self.window._finish_close()


class MainWindow(QMainWindow):
    def __init__(self, demo=False, root=None, settings=None, backend_factory=None):
        super().__init__()
        self.demo = demo
        if settings is not None:
            self.settings = settings
        elif demo:
            self.settings = QSettings("PS2RecompLauncher", "LauncherDemo")
        else:
            self.settings = QSettings("PS2RecompLauncher", "Launcher")

        if backend_factory is not None:
            self.backend_factory = backend_factory
        elif demo:
            from .demo import DemoBackend
            self.backend_factory = DemoBackend
        else:
            self.backend_factory = RealBackend

        saved = self.settings.value("workspace/root", "", type=str)
        self.root = Path(root or saved or default_root()).expanduser()
        self.backend = self.backend_factory(self.root)

        self._workers = set()
        self._closing = False
        self._close_ready = False
        self.busy = False
        self.control = None
        self.active_kind = ""
        self.active_serial = None
        self.projects = {}
        self.selected = None
        self.known_env = {}
        self.processes = {}
        self.session_logs = {}
        self.known_logs = {}
        self.step_states = {}
        self._step_cache = {}
        self._log_generation = 0
        self._log_loading = False
        self._log_pending = False
        self._completion = None
        self._rendering = False

        self.setWindowTitle("PS2 Recomp Launcher" + (" — демо" if demo else ""))
        self.resize(1320, 860)
        self.setMinimumSize(1120, 760)
        self.setStyleSheet(DARK_STYLE)
        self._build_ui()
        self._restore_geometry()

        self.process_timer = QTimer(self)
        self.process_timer.setInterval(400)
        self.process_timer.timeout.connect(self._poll_processes)
        self.process_timer.start()

        self.log_timer = QTimer(self)
        self.log_timer.setInterval(2000)
        self.log_timer.timeout.connect(self._auto_logs)
        self.log_timer.start()

        QShortcut(QKeySequence("Ctrl+O"), self, activated=self.choose_game)
        QShortcut(QKeySequence("F5"), self, activated=self.refresh)
        self._update_actions()
        QTimer.singleShot(0, self.refresh)

    # ---------- construction ----------

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(20, 16, 20, 12)
        outer.setSpacing(14)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("PS2 Recomp Launcher", "brand"))
        titles.addWidget(label("Нативный запуск игр из ваших собственных образов дисков", "subtitle"))
        header.addLayout(titles)
        header.addStretch()
        if self.demo:
            header.addWidget(label("ДЕМОРЕЖИМ", "badge"))
        self.add_button = button("＋  Добавить игру (ISO)", self.choose_game, "primary", "Добавить образ диска (Ctrl+O)")
        header.addWidget(self.add_button)
        outer.addLayout(header)

        ws = QHBoxLayout()
        ws.addWidget(label("Рабочая папка", "muted"))
        self.root_edit = QLineEdit(str(self.root))
        self.root_edit.setToolTip("Папка с PS2Recomp и инструментами сборки")
        self.root_edit.editingFinished.connect(self._root_edited)
        self.root_edit.returnPressed.connect(self._root_edited)
        ws.addWidget(self.root_edit, 1)
        self.browse_button = button("Обзор…", self.choose_root)
        ws.addWidget(self.browse_button)
        self.refresh_button = button("Обновить", self.refresh, tip="Обновить библиотеку и проверить инструменты (F5)")
        ws.addWidget(self.refresh_button)
        outer.addLayout(ws)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        outer.addWidget(splitter, 1)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(12)

        lib, libl = card()
        lib_head = QHBoxLayout()
        lib_head.addWidget(label("Библиотека игр", "section"))
        lib_head.addStretch()
        self.count_label = label("0 игр", "muted")
        lib_head.addWidget(self.count_label)
        libl.addLayout(lib_head)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск по названию или серийному номеру")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter_games)
        libl.addWidget(self.search)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Игра / серийный номер", "Серийный номер", "Регион", "Статус"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(54)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setColumnHidden(1, True)
        self.game_delegate = GameDelegate(self.table)
        self.table.setItemDelegateForColumn(0, self.game_delegate)
        h = self.table.horizontalHeader()
        h.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        h.resizeSection(2, 112)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.cellDoubleClicked.connect(self._double_clicked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        libl.addWidget(self.table, 1)

        self.empty_label = label("Библиотека пока пуста. Добавьте образ своего диска.", "muted", True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        libl.addWidget(self.empty_label)
        ll.addWidget(lib, 1)

        tools, tl = card()
        th = QHBoxLayout()
        th.addWidget(label("Инструменты сборки", "section"))
        th.addStretch()
        self.tool_check = button("Проверить снова", self.refresh)
        th.addWidget(self.tool_check)
        tl.addLayout(th)
        self.tool_status = label("Проверка инструментов…", "muted", True)
        tl.addWidget(self.tool_status)

        self.tool_grid = QGridLayout()
        self.tool_grid.setHorizontalSpacing(14)
        self.tool_grid.setVerticalSpacing(6)
        self.tool_labels = {}
        tool_defs = [
            ("ps2recomp_src", "PS2Recomp"),
            ("ps2_analyzer", "Анализатор"),
            ("ps2_recomp", "Рекомпилятор"),
            ("cmake", "CMake"),
            ("ninja", "Ninja"),
            ("cc", "Clang"),
            ("cxx", "Clang++"),
        ]
        for i, (key, name) in enumerate(tool_defs):
            w = label(name, "muted")
            self.tool_labels[key] = (w, name)
            self.tool_grid.addWidget(w, i // 4, i % 4)
        tl.addLayout(self.tool_grid)

        self.problems = QPlainTextEdit()
        self.problems.setReadOnly(True)
        self.problems.setMaximumHeight(112)
        self.problems.setMinimumHeight(65)
        self.problems.hide()
        tl.addWidget(self.problems)
        ll.addWidget(tools)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(12)

        detail, dl = card()
        top = QHBoxLayout()
        self.game_title = label("Игра не выбрана", "gameTitle", True)
        top.addWidget(self.game_title, 1)
        self.lunatea_button = button("Меню Klonoa 2", self.open_lunatea, "primary")
        top.addWidget(self.lunatea_button)
        self.game_badge = label("—", "badge")
        top.addWidget(self.game_badge, 0, Qt.AlignmentFlag.AlignTop)
        dl.addLayout(top)
        self.game_meta = label("Выберите игру в библиотеке или добавьте ISO.", "muted", True)
        dl.addWidget(self.game_meta)
        self.game_path = label("", "muted")
        self.game_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.game_path.setMinimumWidth(50)
        dl.addWidget(self.game_path)

        actions = QHBoxLayout()
        self.prepare_button = button("Подготовить", lambda: self.start_prepare(False), "primary")
        self.play_button = button("▶  Играть", self.play_game, "play")
        self.rebuild_button = button("Пересобрать с нуля", self.confirm_rebuild,
                                     tip="Повторно выполнить все этапы подготовки игры")
        actions.addWidget(self.prepare_button)
        self.native_button = button("▶  Vulkan · Dev", lambda: self.play_game(native=True), "play",
                                    tip="Ускоренная сборка Klonoa 2 PAL. Отдельная карта памяти Dev. F9 открывает отладку.")
        actions.addWidget(self.native_button)
        actions.addWidget(self.play_button)
        actions.addWidget(self.rebuild_button)
        self.dev_button = button("Разработка", self.open_developer, tip="Код, коллизии и отладочное меню (F9)")
        self.dev_button.setShortcut("F9")
        actions.addWidget(self.dev_button)
        actions.addStretch()
        dl.addLayout(actions)

        secondary = QHBoxLayout()
        self.folder_button = button("Открыть папку", self.open_folder)
        self.settings_button = button("Настройки запуска", self.open_settings)
        secondary.addWidget(self.folder_button)
        secondary.addWidget(self.settings_button)
        secondary.addStretch()
        self.learn_check = CheckBox("Искать недостающие функции")
        self.learn_check.setChecked(self.settings.value("prepare/learn", True, type=bool))
        self.learn_check.setToolTip("Автоматически находить пропущенные точки входа и пересобирать игру")
        self.learn_check.toggled.connect(lambda v: self.settings.setValue("prepare/learn", bool(v)))
        secondary.addWidget(self.learn_check)
        dl.addLayout(secondary)
        self.run_summary = label("", "muted", True)
        dl.addWidget(self.run_summary)
        rl.addWidget(detail)

        work, wl = card()
        wh = QHBoxLayout()
        wh.addWidget(label("Ход подготовки", "section"))
        wh.addStretch()
        self.cancel_button = button("Отмена", self.cancel_operation, "danger")
        wh.addWidget(self.cancel_button)
        wl.addLayout(wh)

        self.steps = QTreeWidget()
        self.steps.setHeaderLabels(["Этап", "Состояние"])
        self.steps.setRootIsDecorated(False)
        self.steps.setAlternatingRowColors(True)
        self.steps.setUniformRowHeights(True)
        self.steps.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.steps.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.steps.setMinimumHeight(112)
        self.steps.setMaximumHeight(174)
        wl.addWidget(self.steps)

        self.progress_label = label("Готово к работе", "muted")
        self.progress_label.setMinimumWidth(150)
        wl.addWidget(self.progress_label)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        wl.addWidget(self.progress)

        self.tabs = QTabWidget()
        live = QWidget()
        live.setObjectName("plain")
        lv = QVBoxLayout(live)
        lv.setContentsMargins(0, 6, 0, 0)
        lv.setSpacing(6)
        filter_row = QHBoxLayout()
        self.log_filter = QLineEdit()
        self.log_filter.setPlaceholderText("Фильтр строк журнала…")
        self.log_filter.setClearButtonEnabled(True)
        self.log_filter.textChanged.connect(self._render_live_log)
        filter_row.addWidget(self.log_filter, 1)
        filter_row.addWidget(button("Сохранить…", self.save_log))
        filter_row.addWidget(button("Очистить", self.clear_log, tip="Очистить журнал текущей сессии"))
        lv.addLayout(filter_row)
        self.live_log = self._log_editor()
        self.live_log.setPlaceholderText("Здесь появится журнал извлечения, подготовки и запуска игры.")
        lv.addWidget(self.live_log, 1)
        self.tabs.addTab(live, "Текущий журнал")

        saved_tab = QWidget()
        saved_tab.setObjectName("plain")
        sv = QVBoxLayout(saved_tab)
        sv.setContentsMargins(0, 6, 0, 0)
        sv.setSpacing(6)
        saved_row = QHBoxLayout()
        self.log_choice = ComboBox()
        self.log_choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.log_choice.setMinimumContentsLength(15)
        saved_row.addWidget(self.log_choice, 1)
        saved_row.addWidget(button("Обновить", self.load_saved_logs))
        saved_row.addWidget(button("Открыть файл…", self.choose_log_file))
        sv.addLayout(saved_row)
        self.saved_log = self._log_editor()
        self.saved_log.setPlaceholderText("Сохранённые журналы выбранной игры появятся здесь.")
        sv.addWidget(self.saved_log, 1)
        self.tabs.addTab(saved_tab, "Сохранённые журналы")
        self.tabs.currentChanged.connect(self._tab_changed)
        self.log_choice.currentIndexChanged.connect(self._log_choice_changed)
        wl.addWidget(self.tabs, 1)
        rl.addWidget(work, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 6)
        splitter.setSizes([600, 680])
        self.splitter = splitter

        self.statusBar().showMessage("Демонстрационный режим: реальные файлы и инструменты не используются."
                                     if self.demo else "Используйте только собственные легально полученные образы игр.")

    @staticmethod
    def _log_editor():
        e = QPlainTextEdit()
        e.setReadOnly(True)
        e.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        e.setMaximumBlockCount(10000)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(9)
        e.setFont(font)
        return e

    def _restore_geometry(self):
        try:
            geometry = self.settings.value("window/geometry")
            if geometry:
                self.restoreGeometry(geometry)
        except (TypeError, RuntimeError):
            pass

    # ---------- workers ----------

    def _run(self, fn, success=None, failure=None, progress=False):
        worker = Worker(fn)
        binding = _Binding(self, worker, success, failure, progress)
        self._workers.add(binding)
        worker.start()
        return worker

    def _set_busy(self, value: bool):
        self.busy = value
        self._update_actions()

    def refresh(self):
        if self.busy or self._closing:
            return
        self._refresh_internal()

    def _refresh_internal(self, final_message=None):
        self._set_busy(True)
        self.tool_status.setText("Проверка инструментов…")
        self.tool_status.setObjectName("muted")
        self._repolish(self.tool_status)
        backend = self.backend

        def done(state):
            self._completion = None
            self.projects = {p.serial: p for p in state.projects}
            self.known_env = state.known_env
            self._planned_steps = list(getattr(state, "planned_steps", []) or [])
            self._show_toolchain(state)
            if state.library_error:
                self.append_log("Ошибка библиотеки: " + state.library_error, serial="")
            if self.selected not in self.projects:
                self.selected = next(iter(self.projects), None)
            self.busy = False
            self.active_kind = ""
            self.active_serial = None
            self.control = None
            self._render_library()
            self._show_selected(full=True)
            if final_message:
                self.progress_label.setText(final_message)
                self.statusBar().showMessage(final_message, 8000)
            if state.library_error:
                self.statusBar().showMessage(state.library_error)

        def failed(outcome):
            self.busy = False
            self.active_kind = ""
            self.control = None
            self.progress.setRange(0, 1000)
            self._update_actions()
            self.show_error(describe_error(outcome.error))

        self._run(lambda _: backend.refresh(), done, failed)

    @staticmethod
    def _repolish(w):
        w.style().unpolish(w)
        w.style().polish(w)

    def _show_toolchain(self, state):
        tc = state.toolchain
        if state.problems:
            self.tool_status.setText(f"Обнаружены проблемы: {len(state.problems)}")
            self.tool_status.setObjectName("warning")
            self.problems.setPlainText(chr(10).join("• " + p for p in state.problems))
            self.problems.show()
        else:
            self.tool_status.setText("Все инструменты найдены — можно собирать игры.")
            self.tool_status.setObjectName("good")
            self.problems.clear()
            self.problems.hide()
        self._repolish(self.tool_status)
        for key, (w, name) in self.tool_labels.items():
            value = getattr(tc, key, None) if tc is not None else None
            w.setToolTip(str(value) if value else "Не найдено")
            # Problems are free-form messages; don't claim that each individual
            # tool is verified. Mark all green only when detection is clean.
            color = "#c5cfdf" if tc is not None else "#7f899b"
            w.setStyleSheet(f"color: {color};")
            if tc is not None and not state.problems:
                w.setStyleSheet("color: #62d6a5;")
                w.setText("✓ " + name)
            else:
                w.setText(name)

    # ---------- workspace ----------

    def choose_root(self):
        if self.busy:
            return
        initial = str(self.root)
        folder = QFileDialog.getExistingDirectory(self, "Выберите рабочую папку", initial)
        if folder:
            self.set_root(folder)

    def _root_edited(self):
        text = self.root_edit.text().strip()
        if not text:
            self.root_edit.setText(str(self.root))
            return
        if text == str(self.root) or self.busy:
            return
        self.set_root(text)

    def set_root(self, root):
        if self.busy:
            return False
        if self.processes:
            self.show_error("Перед сменой рабочей папки закройте запущенные игры.")
            self.root_edit.setText(str(self.root))
            return False
        new_root = normalize_path(str(root))
        self.root = new_root
        self.root_edit.setText(str(new_root))
        self.settings.setValue("workspace/root", str(new_root))
        self.settings.sync()
        old = self.backend
        if self.demo and hasattr(old, "stop"):
            old.stop.set()
        self.backend = self.backend_factory(new_root)
        self.projects = {}
        self.selected = None
        self.session_logs = {}
        self.known_logs = {}
        self.step_states = {}
        self._step_cache = {}
        self._log_generation += 1
        self._set_progress(0, "Готово к работе")
        self._render_library()
        self._show_selected(full=True)
        self.refresh()
        return True

    # ---------- library ----------

    def _render_library(self):
        self._rendering = True
        try:
            self.table.setRowCount(0)
            games = sorted(self.projects.values(), key=lambda p: project_title(p).casefold())
            self.table.setRowCount(len(games))
            selected_row = -1
            for r, p in enumerate(games):
                status = project_status(p, p.serial in self.processes or
                                        (self.active_kind == "play" and self.active_serial == p.serial))
                values = [project_title(p), p.serial, project_region(p), status]
                for c, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(f"{value}{chr(10)}{p.dir}" if c == 0 else value)
                    if c == 0:
                        item.setData(Qt.ItemDataRole.UserRole, p.serial)
                        f = item.font()
                        f.setBold(True)
                        item.setFont(f)
                    if c == 3:
                        item.setForeground(QColor(STATUS_COLORS.get(status, "#e5e9f2")))
                    self.table.setItem(r, c, item)
                if p.serial == self.selected:
                    selected_row = r
            if selected_row >= 0:
                self.table.selectRow(selected_row)
        finally:
            self._rendering = False
        self.count_label.setText(f"Игр: {len(self.projects)}")
        self._filter_games()

    def _filter_games(self):
        q = self.search.text().strip().casefold()
        visible = 0
        for r in range(self.table.rowCount()):
            first = self.table.item(r, 0)
            if first is None:
                continue
            text = " ".join(self.table.item(r, c).text() for c in range(4)).casefold()
            hidden = bool(q and q not in text)
            self.table.setRowHidden(r, hidden)
            visible += not hidden
        if not self.projects:
            self.empty_label.setText("Библиотека пока пуста. Добавьте образ своего диска.")
        else:
            self.empty_label.setText("Ничего не найдено.")
        self.empty_label.setVisible(visible == 0)

    def _selection_changed(self):
        if self._rendering:
            return
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        item = self.table.item(rows[0].row(), 0)
        if item is None:
            return
        serial = item.data(Qt.ItemDataRole.UserRole)
        if serial == self.selected:
            return
        self._cache_steps()
        self.selected = serial
        self._show_selected(full=True)

    def _double_clicked(self, row, column):
        p = self.current_project()
        if p and not self.busy:
            if self.native_button.isVisible() and self.native_button.isEnabled():
                self.play_game(native=True)
            elif p.exe:
                self.play_game()

    def current_project(self):
        return self.projects.get(self.selected)

    def _cache_steps(self):
        if self.selected is not None:
            self._step_cache[self.selected] = {
                k: dict(v) for k, v in self.step_states.items()
            }

    def _show_selected(self, full=False):
        p = self.current_project()
        if p is None:
            self.game_title.setText("Игра не выбрана")
            self.game_badge.setText("—")
            self.game_meta.setText("Выберите игру в библиотеке или добавьте ISO.")
            self.game_path.setText("")
            self.game_path.setToolTip("")
            self.run_summary.setText("")
        else:
            running = p.serial in self.processes or (
                self.active_kind == "play" and self.active_serial == p.serial)
            status = project_status(p, running)
            self.game_title.setText(project_title(p))
            self.game_badge.setText(status)
            self.game_badge.setStyleSheet(f"color: {STATUS_COLORS.get(status, '#e5e9f2')};")
            disc = p.disc
            parts = [p.serial, project_region(p)]
            if disc and disc.vmode:
                parts.append(str(disc.vmode))
            self.game_meta.setText("   ·   ".join(parts))
            text = str(p.dir)
            self.game_path.setToolTip(text)
            self.game_path.setText(text)
            opts = p.run
            mode = "строгий" if opts.vu_mode == "strict" else "быстрый"
            self.run_summary.setText(
                f"VU: {mode}    ·    GPU: {'включён' if opts.gpu else 'отключён'}"
                f"    ·    Журнал производительности: {'включён' if opts.perf_log else 'отключён'}"
            )
        if full:
            self.step_states = {
                k: dict(v) for k, v in self._step_cache.get(self.selected, {}).items()
            }
            self._render_steps()
            self._render_live_log()
            self._log_generation += 1
            self.log_choice.blockSignals(True)
            self.log_choice.clear()
            self.log_choice.blockSignals(False)
            self.saved_log.clear()
            if self.tabs.currentIndex() == 1:
                self.load_saved_logs()
        self._update_actions()

    def _update_actions(self):
        if not hasattr(self, "cancel_button"):
            return
        p = self.current_project()
        available = not self.busy and not self._closing
        running = bool(p and p.serial in self.processes)
        self.add_button.setEnabled(available)
        self.browse_button.setEnabled(available and not self.processes)
        self.root_edit.setEnabled(available and not self.processes)
        self.refresh_button.setEnabled(available)
        self.tool_check.setEnabled(available)
        self.prepare_button.setEnabled(available and p is not None and not running)
        self.rebuild_button.setEnabled(available and p is not None and not running)
        self.play_button.setEnabled(available and p is not None and bool(p.exe) and not running)
        from ..developer import native_available
        native = not self.demo and native_available(p)
        self.lunatea_button.setVisible(native)
        self.lunatea_button.setEnabled(native and available and not running)
        if native:
            self.run_summary.setText("Vulkan · Dev    /    GPU и звук включены    /    Отдельная карта памяти    /    F9 для отладки")
        self.native_button.setVisible(native)
        self.native_button.setEnabled(native and available and not running)
        self.play_button.setText("Обычный запуск" if native else "▶  Играть")
        dev_live = running and getattr(self.processes[p.serial], "is_dev_session", False)
        self.dev_button.setEnabled(available and not self.demo and p is not None and (not running or dev_live))
        self.settings_button.setEnabled(available and p is not None)
        self.folder_button.setEnabled(not self._closing and p is not None)
        self.learn_check.setEnabled(available)
        can_cancel = (
            self.control is not None
            and self.active_kind in ("add", "prepare")
            and not self.control.requested
        )
        # Once the actual pipeline operation is over, only a refresh remains.
        if getattr(self, "_operation_ended", False):
            can_cancel = False
        self.cancel_button.setEnabled(can_cancel)
        self.table.setEnabled(not self._closing)

    # ---------- operations ----------

    def choose_game(self):
        if self.busy or self._closing:
            return
        initial = self.settings.value("workspace/last_iso_dir", "", type=str)
        filename, _ = QFileDialog.getOpenFileName(
            self, "Выберите образ диска PS2", initial,
            "Образы дисков (*.iso *.ISO);;Все файлы (*)",
        )
        if filename:
            self.settings.setValue("workspace/last_iso_dir", str(Path(filename).parent))
            self.request_add_game(Path(filename))

    def request_add_game(self, iso: Path):
        if self.busy or self._closing:
            return
        backend = self.backend
        self._set_busy(True)

        def consent(text):
            self._set_busy(False)
            if self._closing:
                return
            dialog = ConsentDialog(iso, text, self)
            if dialog.exec() == QDialog.DialogCode.Accepted and dialog.check.isChecked():
                self.start_add_game(iso, confirmed=True)

        def failed(outcome):
            self._set_busy(False)
            self.show_error(describe_error(outcome.error))

        self._run(lambda _: backend.consent_text(), consent, failed)

    def start_add_game(self, iso: Path, confirmed=False):
        if confirmed is not True:
            self.show_error("Для добавления игры необходимо подтвердить право на использование образа.")
            return
        if self.busy:
            return
        backend = self.backend
        control = self._begin("add", "", f"Добавление игры: {iso}")

        def task(progress):
            return backend.add_game(Path(iso), True, progress, control)

        def success(project):
            if project is None:
                raise LauncherError("Конвейер не вернул добавленную игру.")
            # Persist the workspace used for the first added game as well.
            self.settings.setValue("workspace/root", str(self.root))
            self.selected = project.serial
            self._added_serial = project.serial
            self.projects[project.serial] = project
            self._step_cache[project.serial] = {
                k: dict(v) for k, v in self.step_states.items()
            }
            self.session_logs.setdefault(project.serial, deque(maxlen=10000)).extend(
                self.session_logs.get("", deque())
            )
            self._end_operation("ok", f"Игра добавлена: {project_title(project)}")

        self._run(task, success, self._operation_failed, progress=True)

    def _begin(self, kind, serial, message):
        # Align the displayed view with the operation.
        if kind == "add":
            self._cache_steps()
        self.active_kind = kind
        self.active_serial = serial
        if kind == "add":
            self.session_logs[""] = deque(maxlen=10000)
            self._added_serial = None
        self.control = CancelControl()
        self._operation_ended = False
        self.busy = True
        if kind in ("add", "prepare"):
            self.active_steps = {}
            if kind == "add" or self.selected == serial:
                self.step_states = self.active_steps
            if kind != "add":
                self._step_cache[serial] = self.active_steps
            self._render_steps()
        self.tabs.setCurrentIndex(0)
        if kind == "add":
            self.live_log.clear()
        self.append_log(message, serial=serial)
        self._set_progress(None, message)
        self._update_actions()
        return self.control

    def confirm_rebuild(self):
        p = self.current_project()
        if not p or self.busy:
            return
        if self._confirm(
            "Пересобрать с нуля",
            f"Повторно выполнить все этапы подготовки игры «{project_title(p)}»?",
            "Пересобрать",
        ):
            self.start_prepare(True)

    def start_prepare(self, force=False):
        p = self.current_project()
        if p is None or self.busy or p.serial in self.processes:
            return
        serial = p.serial
        backend = self.backend
        learn = self.learn_check.isChecked()
        title = "Полная пересборка" if force else "Подготовка"
        control = self._begin("prepare", serial, f"{title}: {project_title(p)} ({serial})")
        for step in getattr(self, "_planned_steps", []):
            self.active_steps[step] = {"status": "pending", "message": ""}
        self._render_steps()
        self._run(
            lambda progress: backend.prepare(serial, progress, control, learn=learn, force=force),
            self._prepare_done,
            self._operation_failed,
            progress=True,
        )

    def _prepare_done(self, results):
        results = list(results or [])
        failed = []
        for result in results:
            name = str(getattr(result, "name", "этап"))
            status = enum_value(getattr(result, "status", "pending"))
            message = str(getattr(result, "message", "") or "")
            self.active_steps[name] = {"status": status, "message": message}
            log_file = getattr(result, "log_file", None)
            if log_file:
                self.known_logs.setdefault(self.active_serial, [])
                if Path(log_file) not in self.known_logs[self.active_serial]:
                    self.known_logs[self.active_serial].append(Path(log_file))
            state = STEP_STATES.get(status, ("?", status, ""))[1]
            self.append_log(
                f"{STEP_NAMES.get(name, name)}: {state}" + (f" — {message}" if message else ""),
                serial=self.active_serial,
            )
            if status == "failed" or (self.control and self.control.requested and status == "pending"):
                if status == "failed":
                    failed.append(message or STEP_NAMES.get(name, name))

        if self.control and self.control.requested:
            for step in self.active_steps.values():
                if step["status"] in ("failed", "running"):
                    step["status"] = "cancelled"
            self._end_operation("cancelled", "Операция отменена.")
        elif failed:
            self._end_operation("failed", "Подготовка завершилась с ошибкой.")
            if not self._closing:
                self.show_error("Подготовка завершилась с ошибкой:" + chr(10) + chr(10).join(failed))
        else:
            incomplete = [r for r in results if enum_value(getattr(r, "status", "")) in ("pending", "running")]
            if incomplete:
                self._end_operation("failed", "Подготовка не завершена: некоторые этапы не выполнены.")
            else:
                self._end_operation("ok", "Игра подготовлена к запуску.")

    def _operation_failed(self, outcome):
        exc = outcome.error
        cancelled = isinstance(exc, BaseException) and (
            is_cancel_error(exc) or (self.control is not None and self.control.requested)
        )
        if cancelled:
            self.append_log(describe_error(exc), serial=self.active_serial)
            self._end_operation("cancelled", "Операция отменена.")
        else:
            message = describe_error(exc)
            self.append_log("Ошибка: " + message, serial=self.active_serial)
            if not isinstance(exc, LauncherError) and outcome.details:
                self.append_log(outcome.details.rstrip(), serial=self.active_serial)
            self._end_operation("failed", "Ошибка: " + message)
            if not self._closing:
                self.show_error(message)

    def _end_operation(self, status, message):
        self._operation_ended = True
        active = getattr(self, "active_steps", {}) if self.active_kind in ("add", "prepare") else {}
        for step in active.values():
            if step["status"] == "running":
                step["status"] = status
        if self.active_kind != "add" and self.active_serial:
            if self.active_kind == "prepare":
                self._step_cache[self.active_serial] = {k: dict(v) for k, v in active.items()}
        if self.active_kind == "add" and self.selected in self.projects and status == "ok":
            self._step_cache[self.selected] = {k: dict(v) for k, v in active.items()}

        final_serial = self.active_serial or ""
        if self.active_kind == "add" and status == "ok" and getattr(self, "_added_serial", None):
            final_serial = self._added_serial
        self.append_log(message, serial=final_serial)
        if status == "ok":
            self._set_progress(1.0, message)
        else:
            self._set_progress(0.0, message)
        self.control = None

        if self.active_kind in ("add", "prepare", "remove"):
            self.active_kind = "refresh"
            self.active_serial = None
            self._update_actions()
            self._refresh_internal(final_message=message)
        else:
            self.busy = False
            self.active_kind = ""
            self.active_serial = None
            self._render_library()
            self._show_selected()

    def cancel_operation(self):
        if self.control is None or self.active_kind not in ("add", "prepare"):
            return
        if self.control.cancel():
            self.append_log("Запрошена отмена. Ожидание остановки…", serial=self.active_serial or "")
            self.progress_label.setText("Отмена операции…")
        else:
            self.show_error("Эта версия конвейера не поддерживает отмену операции.")
        self._update_actions()

    def handle_progress(self, step, fraction, line):
        if self.active_kind not in ("add", "prepare"):
            return
        steps = self.active_steps
        if step:
            if step not in steps:
                for value in steps.values():
                    if value["status"] == "running":
                        # The progress contract has no explicit completion event.
                        value["status"] = "ok"
            elif steps[step]["status"] != "running":
                for key, value in steps.items():
                    if key != step and value["status"] == "running":
                        value["status"] = "ok"
            entry = steps.setdefault(step, {"status": "running", "message": ""})
            entry["status"] = "running"
            if line:
                entry["message"] = clean_text(line)
        if line:
            self.append_log(line, serial=self.active_serial or "")
        title = STEP_NAMES.get(step, step) if step else "Выполнение…"
        try:
            value = None if fraction is None else max(0.0, min(1.0, float(fraction)))
        except (TypeError, ValueError):
            value = None
        if value is not None and value != value:
            value = None
        suffix = f" — {round(value * 100)}%" if value is not None else ""
        if not (self.control and self.control.requested):
            self._set_progress(value, title + suffix)
        if self.active_kind != "add" and self.selected == self.active_serial or self.active_kind == "add":
            self.step_states = steps
            self._render_steps()

    def _set_progress(self, value, text):
        if value is None:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(value * 1000))
        self.progress_label.setText(text)

    def _render_steps(self):
        # Update existing rows to keep large build logs responsive.
        entries = list(self.step_states.items())
        existing = [
            self.steps.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
            for i in range(self.steps.topLevelItemCount())
        ]
        if existing != [name for name, _ in entries]:
            self.steps.clear()
            for name, _ in entries:
                item = QTreeWidgetItem()
                item.setData(0, Qt.ItemDataRole.UserRole, name)
                self.steps.addTopLevelItem(item)
        changed_running = None
        for i, (name, data) in enumerate(entries):
            item = self.steps.topLevelItem(i)
            icon, text, color = STEP_STATES.get(data["status"], ("?", data["status"], "#929db0"))
            first = f"{icon}   {STEP_NAMES.get(name, name)}"
            if item.text(0) != first:
                item.setText(0, first)
                if data["status"] == "running":
                    changed_running = item
            item.setText(1, text)
            item.setForeground(1, QColor(color))
            item.setToolTip(0, data.get("message") or name)
            item.setToolTip(1, data.get("message") or text)
        if changed_running is not None:
            self.steps.scrollToItem(changed_running)

    # ---------- play and project actions ----------

    def play_game(self, *, native=False):
        p = self.current_project()
        if not p or self.busy or p.serial in self.processes:
            return
        if not native and not p.exe:
            self.show_error("Сначала подготовьте игру.")
            return
        serial = p.serial
        backend = self.backend
        self._begin("play", serial, f"Запуск игры: {project_title(p)}")
        self._render_library()
        self._show_selected()

        def success(process):
            if process is None:
                raise LauncherError("Конвейер не вернул процесс игры.")
            if isinstance(process, int):
                self._end_operation("ok" if process == 0 else "failed",
                                    f"Игра завершилась с кодом {process}.")
                return
            self.processes[serial] = process
            self._end_operation("ok", "Игра запущена.")
            self._poll_processes()

        def launch(_):
            if not native:
                return backend.play(serial)
            from ..developer import Lab
            from .lunatea_settings import launch_env
            lab = Lab(backend.get(serial), backend.toolchain)
            if not lab.pal:
                raise LauncherError("Профиль PAL не совпадает с текущей игрой.")
            lab.p.run.extra_env = {**lab.p.run.extra_env, **launch_env()}
            process = lab.start()
            process.is_dev_session = True
            return process

        self._run(launch, success, self._operation_failed)

    def _poll_processes(self):
        changed = False
        for serial, process in list(self.processes.items()):
            try:
                code = process.poll()
            except Exception as exc:
                code = -1
                self.append_log(f"Ошибка отслеживания игры: {describe_error(exc)}", serial=serial)
            if code is not None:
                del self.processes[serial]
                changed = True
                self.append_log(f"Игра завершилась с кодом {code}.", serial=serial)
                self.statusBar().showMessage(f"{serial}: игра завершилась с кодом {code}.", 8000)
        if changed:
            self._render_library()
            self._show_selected()

    def open_folder(self):
        p = self.current_project()
        if p is None:
            return
        if self.demo:
            self.statusBar().showMessage(f"Деморежим: виртуальная папка {p.dir}", 8000)
            self.append_log(f"Деморежим: виртуальная папка игры — {p.dir}", serial=p.serial)
            return
        folder = Path(p.dir)

        def check(_):
            if not folder.is_dir():
                raise LauncherError(f"Папка игры не найдена: {folder}")
            return folder

        def opened(path):
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                self.show_error(f"Не удалось открыть папку: {path}")

        self._run(check, opened)

    def open_lunatea(self):
        from .lunatea import Lunatea, SERIAL
        if self.busy or SERIAL in self.processes:
            return
        menu = Lunatea(self.root)
        if not menu.try_lock():
            return
        self._menu = menu
        def resume():
            if menu.proc and menu.proc.poll() is None:
                self.processes[SERIAL] = menu.proc
                self.known_logs.setdefault(SERIAL, []).append(Path(menu.proc.log_file))
            self.show()
            self._show_selected()
            menu.deleteLater()
            self._menu = None
        menu.finished.connect(resume)
        menu.show()
        self.hide()

    def open_developer(self):
        p = self.current_project()
        if not p or self.busy or self.demo:
            return
        process = self.processes.get(p.serial)
        if process is not None and not getattr(process, "is_dev_session", False):
            return
        try:
            from .developer import DeveloperDialog
            from ..developer import Lab
            from copy import deepcopy
            from .lunatea_settings import launch_env
            lab = Lab(deepcopy(p), self.backend.toolchain)
            if lab.pal:
                lab.p.run.extra_env = {**lab.p.run.extra_env, **launch_env()}
            if not self.backend.toolchain:
                self.show_error("Сначала выполните подготовку игры и проверьте инструменты.")
                return
            dialog = DeveloperDialog(lab, self, process)
            dialog.exec()
            if dialog.running():
                dialog.proc.is_dev_session = True
                self.processes[p.serial] = dialog.proc
            self._show_selected()
            dialog.deleteLater()
        except Exception as exc:
            self.show_error(str(exc))

    def open_settings(self):
        p = self.current_project()
        if not p or self.busy:
            return
        dialog = RunSettingsDialog(p, project_title(p), self.known_env, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.result_options is not None:
            self.save_settings(p.serial, dialog.result_options)

    def save_settings(self, serial, options):
        if self.busy:
            return
        backend = self.backend
        self._set_busy(True)

        def success(updated):
            self.projects[serial] = updated
            self._set_busy(False)
            self._render_library()
            self._show_selected()
            message = "Настройки запуска сохранены."
            if serial in self.processes:
                message += " Они применятся при следующем запуске игры."
            self.append_log(message, serial=serial)
            self.statusBar().showMessage(message, 8000)

        def failed(outcome):
            self._set_busy(False)
            self.show_error(describe_error(outcome.error))

        self._run(lambda _: backend.save_run_options(serial, options), success, failed)

    def _context_menu(self, pos):
        item = self.table.itemAt(pos)
        if item is None:
            return
        self.table.selectRow(item.row())
        p = self.current_project()
        if not p:
            return
        menu = QMenu(self)
        for b in (self.prepare_button, self.play_button, self.folder_button, self.settings_button):
            a = menu.addAction(b.text())
            a.setEnabled(b.isEnabled())
            a.triggered.connect(b.click)
        menu.addSeparator()
        remove = menu.addAction("Убрать из библиотеки…")
        remove.setEnabled(not self.busy and p.serial not in self.processes)
        remove.triggered.connect(self.remove_game)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def remove_game(self):
        p = self.current_project()
        if not p or self.busy or p.serial in self.processes:
            return
        if not self._confirm(
            "Убрать из библиотеки",
            f"Убрать «{project_title(p)}» из библиотеки? Файлы игры останутся на диске.",
            "Убрать",
        ):
            return
        serial = p.serial
        backend = self.backend
        self.active_kind = "remove"
        self.active_serial = serial
        self._set_busy(True)
        self._run(
            lambda _: backend.remove(serial),
            lambda _: self._end_operation("ok", "Игра убрана из библиотеки. Файлы сохранены."),
            self._operation_failed,
        )

    # ---------- logs ----------

    def append_log(self, text, serial=None):
        if serial is None:
            serial = self.selected or ""
        lines = clean_text(text).split(chr(10))
        stamp = datetime.now().strftime("%H:%M:%S")
        bucket = self.session_logs.setdefault(serial, deque(maxlen=10000))
        q = self.log_filter.text().casefold()
        current = serial == (self.selected or "")
        # While adding a new game, show its global log directly.
        if self.active_kind == "add" and serial == "":
            current = True
        for line in lines:
            entry = f"{stamp}  {line}"
            bucket.append(entry)
            if current and (not q or q in entry.casefold()):
                self.live_log.appendPlainText(entry)

    def _render_live_log(self):
        serial = self.selected or ""
        if self.active_kind == "add":
            serial = ""
        entries = self.session_logs.get(serial, ())
        q = self.log_filter.text().casefold()
        self.live_log.setPlainText(chr(10).join(e for e in entries if not q or q in e.casefold()))
        bar = self.live_log.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear_log(self):
        self.session_logs[self.selected or ""] = deque(maxlen=10000)
        self.live_log.clear()

    def save_log(self):
        p = self.current_project()
        name = f"{p.serial if p else 'launcher'}.log"
        filename, _ = QFileDialog.getSaveFileName(self, "Сохранить журнал", name, "Журналы (*.log *.txt)")
        if not filename:
            return
        serial = self.selected or ""
        content = chr(10).join(self.session_logs.get(serial, ())) + chr(10)

        def write(_):
            Path(filename).write_text(content, encoding="utf-8")

        self._run(write, lambda _: self.statusBar().showMessage(f"Журнал сохранён: {filename}", 8000))

    def _tab_changed(self, index):
        if index == 1:
            self.load_saved_logs()

    def _auto_logs(self):
        if self.tabs.currentIndex() == 1 and not self._log_loading and not self._closing:
            self.load_saved_logs()

    def load_saved_logs(self):
        if self._closing:
            return
        p = self.current_project()
        if p is None:
            return
        if self._log_loading:
            self._log_pending = True
            return
        self._log_loading = True
        generation = self._log_generation
        backend = self.backend
        previous = list(self.known_logs.get(p.serial, []))
        chosen = self.log_choice.currentData()

        def task(_):
            files = backend.list_logs(p, previous)
            if getattr(self, "_external_log", None):
                owner, external = self._external_log
                if owner == (str(backend.root), p.serial):
                    if all(str(path) != str(external) for _, path in files):
                        files.insert(0, (external.name, external))
            if not files:
                return files, None, ""
            target = files[0][1]
            for _, path in files:
                if chosen is not None and str(path) == str(chosen):
                    target = path
                    break
            return files, target, backend.read_log(target)

        def finish_extra():
            self._log_loading = False
            if self._log_pending:
                self._log_pending = False
                self.load_saved_logs()

        def success(result):
            if generation == self._log_generation:
                files, target, content = result
                current = self.log_choice.currentData()
                if current is not None and str(current) != str(chosen) and str(current) != str(target):
                    self._log_pending = True
                else:
                    self.log_choice.blockSignals(True)
                    self.log_choice.clear()
                    for name, path in files:
                        self.log_choice.addItem(name, str(path))
                    if target is not None:
                        idx = self.log_choice.findData(str(target))
                        self.log_choice.setCurrentIndex(max(0, idx))
                    self.log_choice.blockSignals(False)
                    self._display_saved(content)
            finish_extra()

        def failure(outcome):
            if generation == self._log_generation:
                self.saved_log.setPlainText("Не удалось прочитать журнал: " + describe_error(outcome.error))
            finish_extra()

        self._run(task, success, failure)

    def _display_saved(self, content):
        content = clean_text(content)
        if self.saved_log.toPlainText() == content:
            return
        bar = self.saved_log.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 2
        old = bar.value()
        self.saved_log.setPlainText(content)
        bar.setValue(bar.maximum() if at_end else old)

    def _log_choice_changed(self, index):
        if index >= 0:
            self.load_saved_logs()

    def choose_log_file(self):
        p = self.current_project()
        if p is None:
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "Открыть журнал", str(p.dir), "Журналы (*.log *.txt *.jsonl);;Все файлы (*)"
        )
        if filename:
            path = Path(filename)
            self._external_log = ((str(self.backend.root), p.serial), path)
            self.log_choice.blockSignals(True)
            idx = self.log_choice.findData(str(path))
            if idx < 0:
                self.log_choice.insertItem(0, path.name, str(path))
                idx = 0
            self.log_choice.setCurrentIndex(idx)
            self.log_choice.blockSignals(False)
            self.load_saved_logs()

    # ---------- messages and shutdown ----------

    def _confirm(self, title, text, accept):
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Question)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        yes = box.addButton(accept, QMessageBox.ButtonRole.AcceptRole)
        no = box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton() == yes

    def show_error(self, message):
        self.statusBar().showMessage(message, 12000)
        if self._closing:
            return
        box = QMessageBox(self)
        box.setWindowTitle("PS2 Recomp Launcher — ошибка")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(str(message))
        box.addButton("Закрыть", QMessageBox.ButtonRole.AcceptRole)
        box.exec()

    def closeEvent(self, event):
        if self._close_ready:
            event.accept()
            return
        if self._workers and not self._closing:
            if self.active_kind in ("add", "prepare"):
                if not self._confirm(
                    "Закрыть лаунчер",
                    "Сейчас выполняется операция. Отменить её и закрыть лаунчер после остановки?",
                    "Отменить и закрыть",
                ):
                    event.ignore()
                    return
                if self.control and not self.control.cancel():
                    self.show_error("Не удалось отменить операцию. Дождитесь её завершения.")
                    event.ignore()
                    return
        self.settings.setValue("window/geometry", self.saveGeometry())
        self.settings.sync()
        if self._workers:
            self._closing = True
            self._update_actions()
            self.statusBar().showMessage("Завершение фоновых операций…")
            event.ignore()
            return
        self.process_timer.stop()
        self.log_timer.stop()
        event.accept()

    def _finish_close(self):
        if self._closing and not self._workers:
            self._close_ready = True
            self.process_timer.stop()
            self.log_timer.stop()
            QTimer.singleShot(0, self.close)
