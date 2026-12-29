"""Qt developer workspace for a single prepared project."""

import re
from difflib import unified_diff

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..developer import Monitor, trace_point
from ..devgamemenu import names as level_names
from ..kl_profile import LEVELS
from .devtext import EditorText
from .worker import Worker


def label(text, style="muted"):
    w = QLabel(text)
    w.setObjectName(style)
    w.setWordWrap(False)
    w.setTextFormat(Qt.TextFormat.PlainText)
    return w


def button(text, fn, style=""):
    w = QPushButton(text)
    w.setAutoDefault(False)
    w.setObjectName(style)
    w.clicked.connect(lambda: fn())
    return w


def row(parent, *widgets):
    r = QHBoxLayout()
    for w in widgets:
        if w is None:
            r.addStretch()
        else:
            grow = (isinstance(w, QLineEdit) and w.maximumWidth() > 500) or (
                isinstance(w, QLabel) and w.wordWrap()
            )
            r.addWidget(w, int(grow))
    parent.addLayout(r)


class DeveloperDialog(QDialog):
    def __init__(self, lab, parent=None, process=None):
        super().__init__(parent)
        self.lab = lab
        self.ui = EditorText(lab.p.run.extra_env.get("KL_LANG", "ru"))
        self.proc = process
        self.job = self.name = None
        self.monitor = Monitor()
        self.pending = 0
        self.setWindowTitle(self.ui("title", serial=lab.p.serial))
        self.resize(1060, 730)
        self.setMinimumSize(820, 600)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(12)
        self.state = label("", "badge")
        self.gen_btn = button(self.ui("generate"), self.generate)
        self.gen_btn.setToolTip(self.ui("generation_tip"))
        self.build_btn = button(self.ui("build"), self.build, "primary")
        self.launch = button(self.ui("launch"), self.play, "play")
        row(
            outer,
            label(self.ui("developer"), "brand"),
            None,
            self.state,
            self.gen_btn,
            self.build_btn,
            self.launch,
        )
        outer.addWidget(
            label(
                (
                    "Klonoa 2  ·  PAL  ·  " + lab.p.serial + self.ui("verified")
                    if lab.pal
                    else lab.p.serial + self.ui("generic")
                )
                + self.ui("isolated")
            )
        )
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        self.code_tab()
        self.debug_tab()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1200)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.tabs.addTab(self.log, self.ui("log"))
        self.note = label(self.ui("dev_only"))
        self.note.setWordWrap(True)
        row(outer, self.note, button(self.ui("folder"), self.folder))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(250)
        self.refresh()
        self.filter()
        if process is not None:
            self.tabs.setCurrentIndex(1 if lab.pal else 2)
            self.poll()
        elif not lab.src:
            self.generate()
        elif lab.pal:
            self.open_at(0x1B25F8)
            self.tabs.setCurrentIndex(1)

    def folder(self):
        self.lab.root.mkdir(exist_ok=True, parents=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.lab.root)))

    def code_tab(self):
        page = QWidget()
        self.tabs.addTab(page, self.ui("source_tab"))
        v = QVBoxLayout(page)
        self.query = QLineEdit()
        self.query.setPlaceholderText(self.ui("query"))
        self.query.returnPressed.connect(self.jump)
        self.query.textChanged.connect(self.filter)
        self.only = button(self.ui("only_patches"), self.filter)
        self.only.setCheckable(True)
        row(v, self.query, button(self.ui("go"), self.jump), self.only)
        self.files = QListWidget()
        self.files.itemClicked.connect(lambda item: self.load(item.text()))
        self.files.itemActivated.connect(lambda item: self.load(item.text()))
        self.edit = QPlainTextEdit()
        self.edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.edit.setPlaceholderText(self.ui("select_tip"))
        self.edit.setReadOnly(True)
        split = QSplitter()
        split.addWidget(self.files)
        split.addWidget(self.edit)
        split.setSizes([265, 730])
        v.addWidget(split, 1)
        self.title = label(self.ui("choose_file"))
        self.title.setWordWrap(True)
        self.save_btn = button(self.ui("save"), self.save, "primary")
        self.save_btn.setShortcut("Ctrl+S")
        self.undo_btn = button(self.ui("reset"), self.undo)
        self.trace_btn = button(self.ui("trace"), self.trace)
        self.find = QLineEdit()
        self.find.setMaximumWidth(185)
        self.find.setPlaceholderText(self.ui("find"))
        self.find.returnPressed.connect(self.find_next)
        row(
            v,
            self.title,
            self.find,
            button(self.ui("compare"), self.compare),
            self.trace_btn,
            self.undo_btn,
            self.save_btn,
        )
        self.reindex()

    def reindex(self):
        self.index = {}
        for name in sorted(self.lab.src):
            m = re.search(r"_0x([a-f0-9]+)\.cpp$", name, re.I)
            if m:
                self.index[int(m[1], 16)] = name
        self.entries = None

    def debug_tab(self):
        page = QWidget()
        self.tabs.addTab(page, self.ui("debug_tab"))
        v = QVBoxLayout(page)
        v.setSpacing(13)
        v.addWidget(label(self.ui("zone_change"), "section"))
        self.level = QComboBox()
        self.level.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.level.addItem(self.ui("normal_start"), 0)
        titles = level_names(getattr(self.lab.tc, "root", None), self.ui.language)
        for value in LEVELS:
            title = titles.get(value >> 8)
            text = (
                f"{value:04X}   ·   {title}"
                if title
                else self.ui("zone_id", zone=value, number=value >> 8)
            )
            self.level.addItem(text, value)
        self.warp = button(self.ui("restart"), self.play, "primary")
        self.level.currentIndexChanged.connect(self.refresh)
        self.hp = QSpinBox()
        self.hp.setRange(1, 3)
        self.hp.setValue(3)
        self.lives = QSpinBox()
        self.lives.setRange(0, 99)
        self.lives.setValue(9)
        self.heal = button(self.ui("apply_hp"), lambda: self.send(2, self.hp.value()))
        self.stock = button(self.ui("apply_lives"), lambda: self.send(3, self.lives.value()))
        picker = QHBoxLayout()
        picker.addWidget(self.level, 1)
        picker.addWidget(self.warp)
        v.addLayout(picker)
        row(v, self.hp, self.heal, self.lives, self.stock, None)
        explanation = label(self.ui("restart_tip") if self.lab.pal else self.ui("generic_tip"))
        explanation.setWordWrap(True)
        v.addWidget(explanation)
        v.addWidget(label(self.ui("collision"), "section"))
        self.coords = label(self.ui("no_data"), "badge")
        self.stats = label(self.ui("rays_tip"))
        self.alert = label("", "warning")
        self.alert.setWordWrap(True)
        v.addWidget(self.coords)
        v.addWidget(self.stats)
        self.perf = label(self.ui("metrics_tip"))
        v.addWidget(self.perf)
        v.addWidget(self.alert)
        self.sample = QPlainTextEdit()
        self.sample.setReadOnly(True)
        self.sample.setMaximumBlockCount(150)
        self.sample.setPlaceholderText(self.ui("sample"))
        v.addWidget(self.sample, 1)
        self.raybtn = button(self.ui("collision_function"), lambda: self.open_at(0x1B25F8))
        self.raybtn.setEnabled(self.lab.pal)
        row(
            v,
            label(self.ui("rays_note")),
            None,
            self.raybtn,
        )

    def filter(self):
        q = self.query.text().casefold().strip().removeprefix("0x")
        patched = {p.stem for p in self.lab.patches.glob("*.cpp.json")}
        self.files.clear()
        self.files.addItems(
            sorted(
                n
                for n in self.lab.src
                if q in n.casefold() and (not self.only.isChecked() or n in patched)
            )
        )

    def jump(self):
        try:
            self.open_at(int(self.query.text(), 16))
        except ValueError:
            if self.files.count():
                self.load(self.files.item(0).text())

    def open_at(self, addr):
        name = self.index.get(addr)
        if not name:
            if self.entries is None:
                reg = (
                    self.lab.src["register_functions.cpp"]
                    if "register_functions.cpp" in self.lab.src
                    else ""
                )
                self.entries = {
                    int(v, 16): fn + ".cpp"
                    for fn, v in re.findall(r"= (\w+); // 0x([\da-fA-F]+)", reg)
                }
            name = self.entries.get(addr) or self.index.get(
                max((x for x in self.index if x <= addr), default=-1)
            )
        if not name or name not in self.lab.src:
            self.note.setText(self.ui("missing_address"))
            return
        self.tabs.setCurrentIndex(0)
        if self.load(name):
            self.edit.moveCursor(QTextCursor.MoveOperation.Start)
            if not self.edit.find(f"// 0x{addr:x}:"):
                self.note.setText(self.ui("missing_label"))
            self.edit.centerCursor()

    def find_next(self):
        if not self.edit.find(self.find.text()):
            self.edit.moveCursor(QTextCursor.MoveOperation.Start)
            self.edit.find(self.find.text())

    def confirm(self, title, prompt):
        box = QMessageBox(QMessageBox.Icon.Question, self.ui(title), self.ui(prompt), parent=self)
        yes = box.addButton(self.ui("yes"), QMessageBox.ButtonRole.YesRole)
        no = box.addButton(self.ui("no"), QMessageBox.ButtonRole.NoRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        box.exec()
        return box.clickedButton() is yes

    def discard(self):
        return not self.edit.document().isModified() or self.confirm("editor", "discard")

    def load(self, name, force=False):
        if self.name == name and not force:
            return True
        if not force and not self.discard():
            return False
        try:
            code = self.lab.read(name)
            self.name = name
            self.edit.setPlainText(code)
            self.edit.setReadOnly(bool(self.job))
            self.title.setText(name + (self.ui("patched") if self.lab.patch(name).exists() else ""))
            return True
        except Exception as e:
            self.error(e)
        return False

    def trace(self):
        if not self.name:
            return
        try:
            cursor = self.edit.textCursor()
            b = cursor.block()
            while b.isValid():
                m = re.search(r"// 0x([0-9a-f]+):", b.text(), re.I)
                if m:
                    break
                b = b.previous()
            if not b.isValid():
                raise ValueError(self.ui("trace_select"))
            text = trace_point(self.edit.toPlainText(), int(m[1], 16))
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(text)
            self.open_at(int(m[1], 16))
            self.note.setText(self.ui("trace_added"))
        except Exception as e:
            self.error(e)

    def compare(self):
        if not self.name:
            return
        diff = unified_diff(
            self.lab.src[self.name].splitlines(),
            self.edit.toPlainText().splitlines(),
            fromfile="output/" + self.name,
            tofile="Dev/" + self.name,
            lineterm="",
        )
        dialog = QDialog(self)
        dialog.setWindowTitle(self.ui("diff"))
        dialog.resize(870, 530)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setFont(self.edit.font())
        view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        view.setPlainText("\n".join(diff) or self.ui("unchanged"))
        QVBoxLayout(dialog).addWidget(view)
        dialog.exec()
        dialog.deleteLater()

    def save(self):
        if not self.name:
            return
        try:
            self.lab.save(
                self.name,
                self.edit.toPlainText() + "\n"
                if not self.edit.toPlainText().endswith("\n")
                else self.edit.toPlainText(),
            )
            self.edit.document().setModified(False)
            self.title.setText(
                self.name + (self.ui("patched") if self.lab.patch(self.name).exists() else "")
            )
            self.note.setText(self.ui("saved"))
            self.filter()
            self.refresh()
            return True
        except Exception as e:
            self.error(e)

    def undo(self):
        if self.name and self.confirm("reset_title", "remove_patch"):
            try:
                self.lab.undo(self.name)
                self.load(self.name, True)
                self.filter()
                self.refresh()
            except Exception as e:
                self.error(e)

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def refresh(self):
        busy = bool(self.job)
        live = self.running()
        ready = self.lab.built()
        self.state.setText(
            self.ui("busy")
            if busy
            else self.ui("running")
            if live
            else self.ui("ready")
            if ready
            else self.ui("not_built")
        )
        self.launch.setEnabled(ready and not live and not busy)
        self.gen_btn.setEnabled(not busy and not live)
        self.build_btn.setEnabled(not busy and not live and bool(self.lab.src))
        self.level.setEnabled(self.lab.pal and not busy)
        enabled = live and not busy and not self.pending and self.lab.pal
        self.warp.setText(self.ui("restart" if live else "start_zone"))
        self.warp.setEnabled(
            bool(self.lab.pal and ready and not busy and self.level.currentData())
        )
        for w in [self.heal, self.stock]:
            w.setEnabled(bool(enabled and self.monitor.last.get("player") == "1"))
        for w in [self.save_btn, self.undo_btn, self.trace_btn]:
            w.setEnabled(not busy)
        self.edit.setReadOnly(busy or not self.name)

    def run_job(self, fn, done):
        job = self.job = Worker(fn, self)
        job.progress.connect(self.progress)

        def finish():
            self.job = None
            self.refresh()
            if job.outcome.error:
                self.error(job.outcome.error)
            else:
                done(job.outcome.value)
            job.deleteLater()

        job.finished.connect(finish)
        self.refresh()
        job.start()

    def progress(self, step, fraction, line):
        if line:
            self.log.appendPlainText(line[-600:])
            self.note.setText(self.ui.message(line)[:95])

    def generate(self):
        if self.edit.document().isModified() and not self.save():
            return
        self.tabs.setCurrentIndex(2)

        def done(_):
            self.name = None
            self.edit.clear()
            self.reindex()
            self.filter()
            self.tabs.setCurrentIndex(0)
            self.note.setText(self.ui("generated", count=len(self.lab.src)))
            if self.lab.pal:
                self.open_at(0x1B25F8)
            self.refresh()

        self.run_job(self.lab.generate, done)

    def build(self):
        if self.edit.document().isModified() and not self.save():
            return
        self.tabs.setCurrentIndex(2)
        self.note.setText(self.ui("building"))
        self.run_job(self.lab.build, lambda exe: self.note.setText(self.ui("built")))

    def play(self):
        if self.edit.document().isModified():
            self.note.setText(self.ui("save_first"))
            return
        level = self.level.currentData()
        previous = self.proc if self.running() else None
        if previous is not None:
            if not level or not self.confirm("restart", "confirm_restart"):
                return
            self.note.setText(self.ui("restarting"))

        def started(proc):
            self.proc = proc
            self.monitor = Monitor()
            self.pending = 0
            self.sample.clear()
            self.alert.clear()
            self.coords.setText(self.ui("loading"))
            self.stats.clear()
            self.perf.setText(self.ui("measuring"))
            self.tabs.setCurrentIndex(1 if self.lab.pal else 2)
            self.note.setText(self.ui("started"))
            self.refresh()

        self.run_job(
            lambda cb: (
                self.lab.restart(previous, level) if previous is not None else self.lab.start(level)
            ),
            started,
        )

    def send(self, op, value):
        try:
            self.pending = self.lab.send(op, value)
            self.note.setText(self.ui("sent"))
            self.refresh()
        except Exception as e:
            self.error(e)

    def poll(self):
        if not self.proc:
            return
        m = self.monitor
        before = m.samples
        try:
            for line in m.poll(self.proc.log_file):
                self.log.appendPlainText(line)
                if "[perf]" in line or "[frames]" in line:
                    self.perf.setText(self.ui.performance(m.metrics))
                if "missing-target" in line:
                    self.alert.setText(line[:170])
                if before != m.samples:
                    before = m.samples
                    self.show_sample()
        except OSError as e:
            self.note.setText(str(e))
        if not self.running():
            self.note.setText(self.ui("exit_code", code=self.proc.returncode))
            self.proc = None
            self.refresh()

    def show_sample(self):
        m = self.monitor
        d = m.last
        if self.pending and str(self.pending) == d["seq"]:
            self.pending = 0
            self.note.setText(self.ui("accepted"))
        pos = (
            "   ".join(f"{a.upper()}  {d[a]}" for a in "xyz")
            if d["player"] == "1"
            else self.ui("waiting")
        )
        self.coords.setText(
            self.ui(
                "position",
                level=d["level"].upper(),
                frame=d["frame"],
                hp=d["hp"],
                lives=d["lives"],
                position=pos,
            )
        )
        self.stats.setText(self.ui("rays", rays=m.rays, blocks=m.blocks, hits=m.hits, bad=m.bad))
        self.alert.setText(" ".join(self.ui.message(item) for item in sorted(m.alerts)))
        near = d["near"] if int(d["hits"]) else "—"
        self.sample.appendPlainText(
            f"{d['frame']:>6}     {pos}     {d['hits']} / {d['rays']}     {near}"
        )
        self.refresh()

    def error(self, e):
        detail = self.ui.message(str(e))
        self.note.setText(detail[:110])
        box = QMessageBox(QMessageBox.Icon.Warning, self.ui("error"), "", parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(detail[-1400:])
        box.addButton(self.ui("ok"), QMessageBox.ButtonRole.AcceptRole)
        box.exec()

    def reject(self):
        if self.job:
            self.note.setText(self.ui("wait"))
            return
        if self.discard():
            super().reject()
