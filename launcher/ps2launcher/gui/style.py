DARK_STYLE = r"""
QWidget {
    background-color: #11151d;
    color: #e5e9f2;
    font-size: 13px;
    selection-background-color: #3b5ccc;
    selection-color: #ffffff;
}
QMainWindow, QDialog { background-color: #11151d; }
QLabel, QCheckBox, QRadioButton { background: transparent; border: none; }
QLabel#brand { font-size: 22px; font-weight: 700; color: #f4f6fb; }
QLabel#subtitle, QLabel#muted { color: #929db0; }
QLabel#section { font-size: 15px; font-weight: 650; color: #f0f3fa; }
QLabel#gameTitle { font-size: 22px; font-weight: 700; color: #f4f6fb; }
QLabel#badge {
    background: #252d40; color: #b8c6e6;
    border: 1px solid #35415b; border-radius: 9px; padding: 3px 9px;
}
QLabel#good { color: #62d6a5; }
QLabel#warning { color: #f2c46d; }
QLabel#error { color: #ff8e98; }
QFrame#card {
    background-color: #191f2b;
    border: 1px solid #293243;
    border-radius: 10px;
}
QFrame#card QWidget#plain { background-color: transparent; }
QFrame#separator { background: #293243; max-height: 1px; min-height: 1px; border: none; }

QPushButton {
    background-color: #242c3b;
    border: 1px solid #354054;
    border-radius: 6px;
    padding: 7px 12px;
    color: #e5e9f2;
    min-height: 18px;
}
QPushButton:hover { background-color: #2e384b; border-color: #4b5b76; }
QPushButton:pressed { background-color: #1d2431; }
QPushButton:focus { border-color: #7892f6; }
QPushButton:disabled { background-color: #1c222e; color: #5d6779; border-color: #272f3e; }
QPushButton#primary {
    background-color: #526fe5; border-color: #607df0; color: white; font-weight: 600;
}
QPushButton#primary:hover { background-color: #627ef0; }
QPushButton#primary:pressed { background-color: #425bc7; }
QPushButton#play {
    background-color: #237f65; border-color: #2e9476; color: white; font-weight: 600;
}
QPushButton#play:hover { background-color: #299478; }
QPushButton#primary:disabled, QPushButton#play:disabled {
    background-color: #202736; color: #5d6779; border-color: #2a3344;
}
QPushButton#danger { color: #ff9ba4; }
QPushButton#danger:disabled { color: #5d6779; }

QFrame#card QLineEdit, QLineEdit, QComboBox, QSpinBox {
    background-color: #121720;
    border: 1px solid #343f52;
    border-radius: 6px;
    padding: 6px 9px;
    min-height: 18px;
    color: #e5e9f2;
}
QLineEdit:focus, QComboBox:focus { border-color: #6b87f2; }
QLineEdit:disabled, QComboBox:disabled { color: #667185; background-color: #191f2b; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: none; width: 10px; height: 10px; }
QComboBox QAbstractItemView {
    background-color: #1d2432;
    border: 1px solid #3b475d;
    selection-background-color: #344b91;
    color: #e5e9f2;
}
QTableWidget, QTreeWidget, QListWidget {
    background-color: #141a24;
    alternate-background-color: #171e29;
    border: 1px solid #293243;
    border-radius: 6px;
    outline: none;
    gridline-color: #252e3d;
}
QFrame#card QTableWidget, QFrame#card QTreeWidget, QFrame#card QListWidget {
    background-color: #141a24;
}
QTableWidget::item, QTreeWidget::item { padding: 5px 6px; border: none; }
QTableWidget::item:selected, QTreeWidget::item:selected {
    background-color: #2c3d70; color: #ffffff;
}
QListWidget::item { padding: 6px; border: none; }
QListWidget::item:selected { background-color: #2c3d70; color: white; }
QHeaderView::section {
    background-color: #1d2431;
    color: #9ca8bc;
    border: none;
    border-bottom: 1px solid #2c3546;
    padding: 7px 8px;
    font-weight: 600;
}
QTableCornerButton::section { background: #1d2431; border: none; }
QTableWidget QLineEdit { padding: 2px 5px; }

QPlainTextEdit, QTextEdit, QTextBrowser {
    background-color: #10141c;
    border: 1px solid #293243;
    border-radius: 6px;
    padding: 7px;
    color: #c5cfdf;
}
QFrame#card QPlainTextEdit, QFrame#card QTextEdit, QFrame#card QTextBrowser {
    background-color: #10141c;
}
QTabWidget, QTabWidget::pane, QStackedWidget { border: none; background: transparent; }
QTabBar::tab {
    background: transparent;
    color: #929db0;
    padding: 7px 14px;
    border: none;
    border-bottom: 2px solid transparent;
}
QTabBar::tab:selected { color: #aebdff; border-bottom: 2px solid #6b87f2; }
QTabBar::tab:hover { color: #e5e9f2; }

QProgressBar {
    background-color: #11151d;
    border: 1px solid #2d3749;
    border-radius: 5px;
    min-height: 8px;
    max-height: 8px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk { background-color: #627ff0; border-radius: 4px; }

QCheckBox { spacing: 8px; }
QCheckBox::indicator, QRadioButton::indicator {
    width: 15px; height: 15px;
    border: 1px solid #526078;
    background-color: #121720;
}
QCheckBox::indicator { border-radius: 4px; }
QCheckBox::indicator:checked { background-color: #627ff0; border-color: #7e96f5; }
QCheckBox::indicator:disabled { border-color: #343e50; background-color: #202735; }
QCheckBox:disabled { color: #687388; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #39455a; border-radius: 3px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: #4b5a73; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #39455a; border-radius: 3px; min-width: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QFrame#card QTabBar { background: transparent; }
QSplitter::handle { background: transparent; }
QStatusBar { background: #0e1118; color: #929db0; border-top: 1px solid #252d3b; }
QStatusBar::item { border: none; }
QToolTip {
    background-color: #293244; color: #f0f3fa;
    border: 1px solid #45536c; padding: 5px;
}
QMenu {
    background-color: #1d2432; border: 1px solid #354054; padding: 4px;
}
QMenu::item { padding: 6px 20px; border-radius: 4px; }
QMenu::item:selected { background-color: #304475; }
"""
