from __future__ import annotations

import os

import argparse
import sys
from pathlib import Path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ps2launcher.gui",
        description="Графический лаунчер PS2 Recomp",
    )
    parser.add_argument("--demo", action="store_true", help="демонстрационный режим без реальных инструментов")
    parser.add_argument("--root", help="рабочая папка")
    parser.add_argument("--screenshot", metavar="PNG", help="сохранить снимок окна и выйти")
    args, qt_args = parser.parse_known_args(sys.argv[1:] if argv is None else list(argv))

    try:
        from PySide6.QtCore import QLibraryInfo, QLocale, QSettings, QTemporaryDir, QTimer, QTranslator
        from PySide6.QtGui import QColor, QFontDatabase, QPalette
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:
        print(f"Для графического интерфейса требуется PySide6: {exc}", file=sys.stderr)
        return 1

    app = QApplication.instance() or QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("PS2 Recomp Launcher")
    app.setOrganizationName("PS2RecompLauncher")
    app.setStyle("Fusion")
    QLocale.setDefault(QLocale(QLocale.Language.Russian, QLocale.Country.Russia))

    families = set(QFontDatabase.families())
    for family in ("Segoe UI", "Inter", "Noto Sans", "DejaVu Sans", "Liberation Sans"):
        if family in families:
            font = app.font()
            font.setFamily(family)
            app.setFont(font)
            break

    palette = QPalette()
    for role, color in {
        QPalette.ColorRole.Window: "#11151d",
        QPalette.ColorRole.WindowText: "#e5e9f2",
        QPalette.ColorRole.Base: "#121720",
        QPalette.ColorRole.AlternateBase: "#171e29",
        QPalette.ColorRole.Text: "#e5e9f2",
        QPalette.ColorRole.Button: "#242c3b",
        QPalette.ColorRole.ButtonText: "#e5e9f2",
        QPalette.ColorRole.Highlight: "#3b5ccc",
        QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.ToolTipBase: "#293244",
        QPalette.ColorRole.ToolTipText: "#f0f3fa",
        QPalette.ColorRole.PlaceholderText: "#7f8ba0",
        QPalette.ColorRole.Link: "#91a7ff",
    }.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)

    translator = QTranslator(app)
    trans_dir = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load("qtbase_ru", trans_dir):
        app.installTranslator(translator)

    from .window import MainWindow

    temp = None
    settings = None
    # Automated screenshots must not alter or depend on the user's preferences.
    if args.screenshot:
        temp = QTemporaryDir()
        settings = QSettings(str(Path(temp.path()) / "settings.ini"), QSettings.Format.IniFormat)

    root = args.root
    if not root and not args.demo:
        root = os.environ.get("PS2L_ROOT") or None
    window = MainWindow(demo=args.demo, root=root, settings=settings)
    window.show()
    result_code = [0]

    if args.screenshot:
        elapsed = [0]

        def capture():
            elapsed[0] += 100
            if window.busy or window._workers:
                if elapsed[0] < 15000:
                    QTimer.singleShot(100, capture)
                    return
                result_code[0] = 1
            path = Path(args.screenshot)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                if not window.grab().save(str(path), "PNG"):
                    raise OSError("не удалось сохранить изображение")
            except OSError as exc:
                print(f"Ошибка сохранения снимка: {exc}", file=sys.stderr)
                result_code[0] = 1
            window.close()
            app.quit()

        QTimer.singleShot(400, capture)

    code = app.exec()
    for binding in list(window._workers):
        binding.worker.wait()
    return result_code[0] or code
