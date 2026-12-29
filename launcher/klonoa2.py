"""Portable Klonoa 2 PAL entry point for Windows x64."""
import sys
import time
import traceback
from pathlib import Path
from PySide6.QtCore import QLockFile, QSettings, QThread, Signal, Qt, QLocale
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QProgressBar, QVBoxLayout)
from ps2launcher.release import DATA, SERIAL, prepare
from ps2launcher.gui.lunatea import Lunatea, app_icon
from ps2launcher.gui.lunatea_settings import LANGUAGES, choice

ROOT = Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "launcher-games/settings.ini"
LOG = SETTINGS.parent / "setup.log"
from ps2launcher.gui.setup_text import labels

class Builder(QThread):
    status = Signal(str, int, str)
    error = ""
    def run(self):
        try:
            with LOG.open("w",encoding="utf-8") as log:
                previous = ("",0)
                def report(step, fraction=None, line=""):
                    nonlocal previous
                    if line:
                        print(step, line, file=log, flush=True)
                    now = time.monotonic()
                    if step == previous[0] and now - previous[1] < .16 and fraction != 1:
                        return
                    previous = (step, now)
                    value = -1 if fraction is None else int(fraction*100)
                    self.status.emit(step,value,line or "")
                prepare(ROOT, self.iso, self.confirmed, report)
        except Exception as exc:
            self.error = str(exc)[:650] or type(exc).__name__
            with LOG.open("a", encoding="utf-8") as log:
                traceback.print_exc(file=log)

class Setup(QDialog):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.setWindowTitle("Klonoa 2   •   Recomp   /   PAL")
        self.setWindowIcon(app_icon())
        self.setFixedWidth(630)
        self.setStyleSheet("""
            QDialog { background: #0c2249; }
            QWidget { color: #ebf7ff; font: 10pt 'Segoe UI'; }
            QLineEdit, QComboBox, QAbstractItemView { background:#143463; border:1px solid #588dd6;
                border-radius:7px; padding:8px; selection-background-color:#196cc9; }
            QPushButton { background:#1965a9; border-radius:8px; padding:10px 18px; font-weight:700; }
            QPushButton:hover { background:#2388d7; }
            QPushButton#go { background:#ffcf48; color:#10254d; font-size:12pt; }
            QPushButton#go:hover { background:#ffe78e; }
            QPushButton:disabled, QPushButton#go:disabled { background:#213e68; color:#859ec3; }
            QProgressBar { background:#183765; border:none; border-radius:4px; height:8px; }
            QProgressBar::chunk { background:#ffcc41; border-radius:4px; }
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(26,22,26,24)
        box.setSpacing(13)
        banner = QLabel()
        cover = QPixmap(str(DATA / "gui/lunatea.png")).scaledToWidth(578, Qt.TransformationMode.SmoothTransformation)
        banner.setPixmap(cover.copy(0, 0, 578, 173))
        box.addWidget(banner)
        title = QLabel("KLONOA 2    /    Lunatea’s Veil")
        title.setStyleSheet("font: bold 19pt 'Segoe UI'; color:#ffda5c")
        box.addWidget(title)
        self.prompt = QLabel()
        box.addWidget(self.prompt)
        row = QHBoxLayout()
        self.path = QLineEdit()
        self.path.setPlaceholderText("Путь к файлу .iso")
        self.browse = QPushButton("Обзор…")
        self.browse.clicked.connect(self.pick)
        row.addWidget(self.path,1)
        row.addWidget(self.browse)
        box.addLayout(row)
        languages = QHBoxLayout()
        self.langname = QLabel()
        languages.addWidget(self.langname)
        self.lang = QComboBox()
        self.lang.addItems(list(LANGUAGES.values()))
        initial = choice(settings,"language") if settings.contains("language") else QLocale.system().name()[:2]
        self.lang.setCurrentIndex(list(LANGUAGES).index(initial if initial in LANGUAGES else "en"))
        languages.addWidget(self.lang)
        box.addLayout(languages)
        self.confirm = QCheckBox("Я имею право использовать этот образ игры.")
        box.addWidget(self.confirm)
        self.step = QLabel("Сборка выполняется один раз. Сохраните ISO и папку лаунчера.")
        self.step.setWordWrap(True)
        self.step.setTextFormat(Qt.TextFormat.PlainText)
        box.addWidget(self.step)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        box.addWidget(self.progress)
        self.go = QPushButton("Собрать игру для Windows")
        self.go.setObjectName("go")
        self.go.clicked.connect(self.start)
        box.addWidget(self.go)
        self.worker = None
        self.controls = [self.path,self.browse,self.lang,self.confirm,self.go]
        self.path.textChanged.connect(self.validate)
        self.confirm.toggled.connect(self.validate)
        self.lang.currentIndexChanged.connect(self.translate)
        self.translate()
        self.validate()

    def translate(self):
        self.texts = labels(list(LANGUAGES)[self.lang.currentIndex()])
        self.prompt.setText(self.texts["choose"]+"   •   PAL   •   SCES_503.54")
        self.path.setPlaceholderText(self.texts["path"])
        for item, name in [(self.browse,"browse"),(self.langname,"language"),(self.confirm,"confirm"),
                           (self.step,"help"),(self.go,"build_btn")]:
            item.setText(self.texts[name])

    def validate(self):
        self.go.setEnabled(bool(self.path.text().strip()) and self.confirm.isChecked())

    def pick(self):
        path,_ = QFileDialog.getOpenFileName(self,"Klonoa 2  •  PAL","","PS2 (*.iso)")
        if path:
            self.path.setText(path)

    def start(self):
        path = Path(self.path.text().strip().strip('"'))
        if not path.is_file() or path.suffix.lower() != ".iso":
            self.step.setText(self.texts["invalid"])
            return
        self.worker = Builder(self)
        self.worker.iso = path.resolve()
        self.worker.confirmed = self.confirm.isChecked()
        for widget in self.controls:
            widget.setEnabled(False)
        self.worker.status.connect(self.report)
        self.worker.finished.connect(self.done)
        self.worker.start()

    def report(self,step,value,line):
        self.progress.setRange(0,0 if value<0 else 100)
        self.progress.setValue(max(0,value))
        info = line[:75] if line and (line.isascii() or self.lang.currentIndex()==0) else ""
        self.step.setText(self.texts.get(step,step) + (f"  {value}%" if value>=0 else "") + "\n" + info)

    def done(self):
        if self.worker.error:
            self.progress.setRange(0,100)
            self.progress.setValue(0)
            self.step.setText(self.texts["error"]+" • "+str(LOG))
            QMessageBox.warning(self, "Klonoa 2", self.worker.error)
            for widget in self.controls:
                widget.setEnabled(True)
            self.validate()
            return
        self.settings.setValue("language",list(LANGUAGES)[self.lang.currentIndex()])
        self.settings.sync()
        self.accept()

    def reject(self):
        if not self.worker or not self.worker.isRunning():
            super().reject()

def main():
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())
    try:
        SETTINGS.parent.mkdir(exist_ok=True)
        guard = QLockFile(str(SETTINGS.parent/"portable.lock"))
        if not guard.tryLock(0):
            raise RuntimeError("Закройте другой экземпляр лаунчера и проверьте доступ на запись.")
        settings = QSettings(str(SETTINGS), QSettings.Format.IniFormat)
        QLocale.setDefault(QLocale(choice(settings,"language")))
        if "--smoke" in sys.argv:
            return smoke(app,settings)
        if len(sys.argv)==4 and sys.argv[1:3]==["--build","--i-own-this-disc"]:
            worker = Builder()
            worker.iso = Path(sys.argv[3]).resolve()
            worker.confirmed = True
            worker.start()
            worker.wait()
            return 1 if worker.error else 0
        ready = False
        if "--rebuild" not in sys.argv and (SETTINGS.parent/SERIAL/"developer/built.json").is_file():
            try:
                view = Lunatea(ROOT,settings)
                ready = view.make_lab().built()
                view.deleteLater()
            except Exception:
                ready = False
        if not ready and Setup(settings).exec()!=QDialog.DialogCode.Accepted:
            return 0
        view = Lunatea(ROOT,settings)
        if not view.try_lock():
            return 1
        view.showFullScreen() if view.opts[0] else view.show()
        return app.exec()
    except Exception:
        error = traceback.format_exc()
        if "--smoke" in sys.argv or "--build" in sys.argv:
            (SETTINGS.parent/"smoke-error.txt").write_text(error,"utf8")
        else:
            QMessageBox.critical(None,"Klonoa 2",error[-900:])
        return 2

def smoke(app, settings):
    from ps2launcher.devdialogue import catalogue
    from ps2launcher.toolchain import detect_toolchain
    from kltext.native import pack
    from ps2launcher.devlocal import _generators
    import tomlkit
    test = Setup(settings)
    test.grab().save(str(SETTINGS.parent/"setup.png"))
    view = Lunatea(ROOT,settings)
    view.grab().save(str(SETTINGS.parent/"home.png"))
    tc = detect_toolchain(ROOT)
    if tc.problems or view.cover.isNull() or not pack(catalogue()) or not _generators():
        raise RuntimeError(str(tc.problems))
    if (SETTINGS.parent/SERIAL/"developer/built.json").is_file():
        lab = view.make_lab()
        lang = next((arg for arg in sys.argv if arg in LANGUAGES),"en")
        lab.p.run.extra_env.update(KL_LAB_CAPTURE="257",KL_HEIGHT="720",KL_LANG=lang)
        capture = lab.root / "lab-0257.png"
        before = capture.stat().st_mtime_ns if capture.exists() else 0
        proc = lab.start(0x0200)
        try:
            until = time.monotonic()+45
            while proc.poll() is None and time.monotonic()<until:
                if capture.is_file() and capture.stat().st_mtime_ns!=before and not QPixmap(str(capture)).isNull():
                    return 0
                app.processEvents()
                time.sleep(.15)
            raise RuntimeError(f"No new frame. See {proc.log_file}")
        finally:
            if proc.poll() is None:
                lab.close_session(proc)
    return 0

if __name__=="__main__":
    sys.exit(main())
