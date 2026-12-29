from __future__ import annotations

import os
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView,
    QLabel, QPushButton, QStyle, QStyleOptionButton,
    QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout,
)

from ..models import RunOptions


class CheckBox(QCheckBox):
    """Checkbox with a clearly visible check mark in the dark theme."""

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            opt = QStyleOptionButton()
            self.initStyleOption(opt)
            r = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, self)
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(QColor("#ffffff" if self.isEnabled() else "#8993a5"), 1.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            from PySide6.QtCore import QPointF
            p.drawPolyline([
                QPointF(r.left() + r.width() * .25, r.top() + r.height() * .52),
                QPointF(r.left() + r.width() * .43, r.top() + r.height() * .70),
                QPointF(r.left() + r.width() * .76, r.top() + r.height() * .31),
            ])
            p.end()


class ComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        from PySide6.QtCore import QPointF
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#aab6ca" if self.isEnabled() else "#5d6779"), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        x = self.width() - 16
        y = self.height() / 2
        p.drawPolyline([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)])
        p.end()


class ConsentDialog(QDialog):
    def __init__(self, iso, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Подтверждение прав на игру")
        self.setMinimumSize(560, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)

        title = QLabel("Подтверждение прав на игру")
        title.setObjectName("gameTitle")
        layout.addWidget(title)

        file_label = QLabel(str(iso))
        file_label.setTextFormat(Qt.TextFormat.PlainText)
        file_label.setObjectName("muted")
        file_label.setWordWrap(True)
        file_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(file_label)

        self.text = QTextBrowser()
        self.text.setPlainText(text)
        self.text.setOpenExternalLinks(False)
        layout.addWidget(self.text, 1)

        self.check = CheckBox("Я прочитал(а) условия и подтверждаю своё право использовать игру")
        self.check.setChecked(False)
        layout.addWidget(self.check)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        self.accept_button = QPushButton("Добавить игру")
        self.accept_button.setObjectName("primary")
        self.accept_button.setEnabled(False)
        self.accept_button.setAutoDefault(False)
        cancel.setDefault(True)
        self.check.toggled.connect(self.accept_button.setEnabled)
        self.accept_button.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self.accept_button)
        layout.addLayout(buttons)

    def accept(self):
        if self.check.isChecked() and self.text.toPlainText().strip():
            super().accept()


class RunSettingsDialog(QDialog):
    def __init__(self, project, title: str, known_env: dict[str, str], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Настройки запуска — {title}")
        self.resize(680, 660)
        opts = getattr(project, "run", None) or RunOptions()
        self.result_options = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        heading = QLabel("Настройки запуска")
        heading.setObjectName("gameTitle")
        layout.addWidget(heading)
        sub = QLabel(f"{title} · {project.serial}")
        sub.setObjectName("muted")
        sub.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(sub)

        layout.addWidget(QLabel("Режим векторных процессоров VU"))
        self.vu = ComboBox()
        self.vu.addItem("Быстрый (fast)", "fast")
        self.vu.addItem("Строгий, точный (strict)", "strict")
        index = self.vu.findData(opts.vu_mode)
        self.vu.setCurrentIndex(index if index >= 0 else 0)
        layout.addWidget(self.vu)

        self.gpu = CheckBox("Использовать видеокарту для отрисовки (GPU)")
        self.gpu.setChecked(bool(opts.gpu))
        layout.addWidget(self.gpu)
        self.perf = CheckBox("Записывать журнал производительности")
        self.perf.setChecked(bool(opts.perf_log))
        layout.addWidget(self.perf)

        note = QLabel("Режимы VU и GPU зависят от поддержки используемой версии рантайма.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)

        env_title = QLabel("Дополнительные переменные окружения")
        env_title.setObjectName("section")
        layout.addSpacing(6)
        layout.addWidget(env_title)

        known_row = QHBoxLayout()
        self.known = ComboBox()
        self.known.addItem("Выберите известную переменную…", "")
        for i, (name, desc) in enumerate(known_env.items(), 1):
            self.known.addItem(name, name)
            self.known.setItemData(i, desc, Qt.ItemDataRole.ToolTipRole)
        self.known_env = dict(known_env)
        self.add_known_button = QPushButton("Добавить выбранную")
        self.add_known_button.clicked.connect(self._add_known)
        known_row.addWidget(self.known, 1)
        known_row.addWidget(self.add_known_button)
        layout.addLayout(known_row)

        self.description = QLabel("")
        self.description.setObjectName("muted")
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        self.description.setWordWrap(True)
        self.description.setMinimumHeight(34)
        layout.addWidget(self.description)
        self.known.currentIndexChanged.connect(self._known_changed)
        self._known_changed()

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Переменная", "Значение"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        layout.addWidget(self.table, 1)
        for k, v in (opts.extra_env or {}).items():
            self.add_row(str(k), "" if v is None else str(v))

        row = QHBoxLayout()
        add = QPushButton("Добавить строку")
        add.clicked.connect(lambda: self.add_row("", "", edit=True))
        remove = QPushButton("Удалить строку")
        remove.clicked.connect(self._remove_rows)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        reset = QPushButton("Сбросить")
        reset.setToolTip("Восстановить настройки по умолчанию в этом окне")
        reset.clicked.connect(self._reset)
        row.addWidget(reset)
        layout.addLayout(row)

        self.error = QLabel("")
        self.error.setObjectName("error")
        self.error.setWordWrap(True)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.hide()
        layout.addWidget(self.error)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Сохранить")
        save.setObjectName("primary")
        save.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _known_changed(self):
        name = self.known.currentData()
        self.add_known_button.setEnabled(bool(name))
        self.known.setEnabled(self.known.count() > 1)
        if name:
            self.description.setText(self.known_env.get(name, ""))
        elif self.known_env:
            self.description.setText("Можно выбрать известную переменную или ввести собственную.")
        else:
            self.description.setText("Список известных переменных недоступен. Можно ввести переменные вручную.")

    def _add_known(self):
        name = self.known.currentData()
        if not name:
            return
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item and item.text() == name:
                self.table.setCurrentCell(r, 1)
                return
        self.add_row(name, "1")

    def add_row(self, key="", value="", edit=False):
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(key))
        self.table.setItem(r, 1, QTableWidgetItem(value))
        self.table.setCurrentCell(r, 0)
        if edit:
            self.table.editItem(self.table.item(r, 0))

    def _remove_rows(self):
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()}, reverse=True)
        if not rows and self.table.currentRow() >= 0:
            rows = [self.table.currentRow()]
        for r in rows:
            self.table.removeRow(r)

    def _reset(self):
        defaults = RunOptions()
        self.vu.setCurrentIndex(self.vu.findData(defaults.vu_mode))
        self.gpu.setChecked(defaults.gpu)
        self.perf.setChecked(defaults.perf_log)
        self.table.setRowCount(0)

    def _fail(self, message):
        self.error.setText(message)
        self.error.show()

    def accept(self):
        env = {}
        seen = set()
        for r in range(self.table.rowCount()):
            ki, vi = self.table.item(r, 0), self.table.item(r, 1)
            key = ki.text().strip() if ki else ""
            value = vi.text() if vi else ""
            if not key and not value:
                continue
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                self._fail(
                    f"Строка {r + 1}: имя переменной должно состоять из латинских букв, "
                    "цифр и подчёркиваний и не начинаться с цифры."
                )
                return
            norm = key.upper() if os.name == "nt" else key
            if norm in seen:
                self._fail(f"Строка {r + 1}: переменная {key} указана повторно.")
                return
            if chr(0) in value:
                self._fail(f"Строка {r + 1}: значение содержит недопустимый символ.")
                return
            seen.add(norm)
            env[key] = value
        self.result_options = RunOptions(
            vu_mode=self.vu.currentData(),
            gpu=self.gpu.isChecked(),
            perf_log=self.perf.isChecked(),
            extra_env=env,
        )
        super().accept()
