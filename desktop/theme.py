"""The desktop follows system palette changes unless the user picks an appearance."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QPushButton

LIGHT = dict(bg="#ffffff", rail="#f7f8fa", ink="#1d2025", sub="#636b77", faint="#858d99",
             edge="#e4e7ec", hover="#eaeef3", focus="#afb9c7", accent="#2366c4",
             soft="#eaf2ff", danger="#b75619", inverse="#ffffff", ok="#20845c")
DARK = dict(bg="#1b1c1f", rail="#151619", ink="#eff0f4", sub="#b1b6c0", faint="#999fa9",
            edge="#36393f", hover="#2c2f34", focus="#5b6371", accent="#87bbff",
            soft="#203757", danger="#ffbc7b", inverse="#191b1e", ok="#69c69d")

PATHS = {
    "plus": "M5 12h14 M12 5v14",
    "up": "M12 19V5 M5.5 11.5 12 5l6.5 6.5",
    "panel": "M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2Z M9 4v16",
    "new": "M19 13v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h6 M10 14l.7-3L18 3.7a1.7 1.7 0 0 1 2.4 2.4L13 13.5Z",
    "folder": "M3 7q0-2 2-2h5l2 2h7q2 0 2 2v8q0 2-2 2H5q-2 0-2-2Z M3 10h18",
    "tools": "M14 6a5 5 0 0 0-1 5L4 19a1.65 1.65 0 0 0 2 2l8-9a5 5 0 0 0 6-6l-3 3-3-3 3-3a5 5 0 0 0-3 3Z",
    "settings": "M4 7h5m4 0h7M4 17h9m4 0h3 M13 7a2.5 2.5 0 1 0-5 0 2.5 2.5 0 1 0 5 0 M17 17a2.5 2.5 0 1 0-5 0 2.5 2.5 0 1 0 5 0",
    "mic": "M9 6a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0Z M5.5 11.5a6.5 6.5 0 0 0 13 0 M12 18v3",
    "stop": "M7 6h10q1 0 1 1v10q0 1-1 1H7q-1 0-1-1V7q0-1 1-1Z",
    "down": "M6 10l6 6 6-6",
    "cube": "M12 2 3 7v10l9 5 9-5V7Z M3 7l9 5 9-5 M12 12v10",
    "measure": "M3 15 15 3l6 6L9 21Z M7 11l2 2m1-5 3 3m0-6 2 2",
    "export": "M12 3v12 M7 10l5 5 5-5 M4 15v4q0 1 1 1h14q1 0 1-1v-4",
    "close": "M6 6l12 12M18 6 6 18",
    "plug": "m9 6 9 9m-7-7 4-4m1 9 4-4m-9-2-5 5a4 4 0 0 0 6 6l5-5M7 17l-4 4",
    "chat": "M6 4h12q3 0 3 3v8q0 3-3 3h-7l-6 3v-3q-2 0-2-3V7q0-3 3-3Z",
    "book": "M12 6Q7 3 3 5v14q4-2 9 1 5-3 9-1V5q-4-2-9 1v14",
    "search": "M17 10.5a6.5 6.5 0 1 0-13 0 6.5 6.5 0 1 0 13 0 M15 15l6 6",
    "check": "M5 12l5 5 9-10",
}


def palette() -> dict:
    return DARK if QApplication.instance().property("dark") else LIGHT


def _pixmap(name, tone, size):
    color = palette()[tone]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
           f'<path fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round" '
           f'stroke-linejoin="round" d="{PATHS[name]}"/></svg>')
    pix = QPixmap(size*3, size*3)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pix.setDevicePixelRatio(3)
    return pix


def icon(name, tone="ink", size=18):
    result = QIcon(_pixmap(name, tone, size))
    if name == "up":
        result.addPixmap(_pixmap(name, "sub", size), QIcon.Mode.Disabled)
    return result


def decorate(button, name, tone="ink", size=18):
    button.setProperty("glyph", name)
    button.setProperty("tone", tone)
    button.setIconSize(QSize(size, size))
    button.setIcon(icon(name, tone, size))


def button(name, text="", *, tip="", kind="Flat", tone="ink", size=18):
    b = QPushButton(text)
    b.setObjectName(kind)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setToolTip(tip or text.strip())
    b.setAccessibleName(tip or text.strip())
    if name:
        decorate(b, name, tone, size)
    if not text:
        b.setFixedSize(34, 34)
    return b


def style(c):
    return f"""
    QWidget {{
        color:{c['ink']}; font-family:"Microsoft YaHei UI","Segoe UI"; font-size:14px;
        selection-background-color:{c['accent']}; selection-color:{c['inverse']};
    }}
    QMainWindow, QDialog, QMessageBox, QWidget#Canvas, QMenu {{ background:{c['bg']}; }}
    QWidget#Rail {{ background:{c['rail']}; border-right:1px solid {c['edge']}; }}
    QLabel {{ background:transparent; border:none; }}
    QLabel#BrandName {{ font:600 18px "Segoe UI"; }}
    QLabel#Headline {{ font-size:29px; font-weight:600; }}
    QLabel#SectionTitle, QLabel#ToolName {{ font-size:17px; font-weight:600; }}
    QLabel#Hint, QLabel#Muted, QPushButton#Mode {{ color:{c['sub']}; font-size:13px; }}
    QLabel#Warning {{ color:{c['danger']}; font-size:13px; }}
    QTextEdit#Assistant {{ font-size:15px; background:transparent; border:0; padding:0; }}
    QTextEdit#User {{ font-size:15px; background:{c['rail']}; border:0; border-radius:15px; padding:12px 16px; }}
    QLabel#File {{ background:{c['soft']}; color:{c['accent']}; border-radius:7px; padding:5px 10px; }}
    QFrame#Composer, QFrame#Review {{ border:1px solid {c['edge']}; border-radius:20px; background:{c['bg']}; }}
    QFrame#Composer[focused="true"] {{ border-color:{c['focus']}; }}
    QFrame#Review {{ background:{c['rail']}; border-radius:14px; }}
    QPushButton, QToolButton {{
        border:1px solid {c['edge']}; background:{c['bg']}; border-radius:8px; padding:7px 12px;
    }}
    QPushButton#Flat, QPushButton#Nav, QPushButton#Mode, QPushButton#Connection {{
        border:0; background:transparent; padding:5px; border-radius:8px;
    }}
    QPushButton#Nav {{ text-align:left; padding:9px 12px; }}
    QPushButton#New {{ text-align:left; padding:10px 12px; font-weight:500; border-radius:10px; }}
    QPushButton#Connection {{ color:{c['sub']}; padding:6px 9px; font-size:13px; }}
    QPushButton#Connection[connected="true"] {{ color:{c['ok']}; }}
    QPushButton#Chip {{ padding:7px 13px; color:{c['sub']}; font-size:13px; border-radius:16px; }}
    QPushButton:hover, QPushButton#Flat:hover, QPushButton#Nav:hover, QPushButton#Mode:hover,
    QPushButton#Connection:hover, QPushButton#Chip:hover, QPushButton#New:hover {{ background:{c['hover']}; }}
    QPushButton#Send, QPushButton#PrimaryBtn, QPushButton#AmberBtn {{
        color:{c['inverse']}; background:{c['ink']}; border:none; padding:8px 16px; font-weight:600;
    }}
    QPushButton#Send {{ padding:0; border-radius:17px; }}
    QPushButton#Send:hover, QPushButton#PrimaryBtn:hover, QPushButton#AmberBtn:hover {{ background:{c['sub']}; }}
    QPushButton:disabled {{ color:{c['faint']}; }}
    QPushButton#Send:disabled, QPushButton#PrimaryBtn:disabled {{ background:{c['edge']}; color:{c['sub']}; }}
    QPlainTextEdit, QTextEdit, QTextBrowser, QLineEdit, QComboBox, QSpinBox, QListWidget {{
        background:{c['bg']}; border:1px solid {c['edge']}; border-radius:8px; padding:7px 9px;
    }}
    QComboBox, QLineEdit {{ min-height:20px; }}
    QLineEdit:focus, QPlainTextEdit:focus {{ border:1px solid {c['focus']}; }}
    QPlainTextEdit#Prompt {{ background:transparent; padding:0; border:none; font-size:16px; placeholder-text-color:{c['faint']}; }}
    QListWidget#History {{ background:transparent; border:0; outline:0; padding:0; }}
    QListWidget::item, QMenu::item {{ padding:8px 10px; border-radius:7px; }}
    QListWidget::item:selected, QListWidget::item:hover, QMenu::item:selected {{
        background:{c['hover']}; color:{c['ink']};
    }}
    QMenu {{ padding:5px; border:1px solid {c['edge']}; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ border:none; background:transparent; }}
    QScrollBar:vertical {{ background:transparent; width:8px; margin:0; }}
    QScrollBar::handle:vertical {{ background:{c['focus']}; min-height:30px; border-radius:4px; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:transparent; }}
    QTabWidget::pane {{ border:0; }}
    QTabBar::tab {{ padding:9px 15px; color:{c['sub']}; border-bottom:2px solid transparent; }}
    QTabBar::tab:selected {{ color:{c['ink']}; border-bottom:2px solid {c['ink']}; }}
    QToolTip {{ background:{c['rail']}; color:{c['ink']}; border:1px solid {c['edge']}; padding:4px; }}
    """


def apply_theme(mode="system"):
    app = QApplication.instance()
    app.setProperty("appearance", mode)
    scheme = app.styleHints().colorScheme()
    dark = scheme == Qt.ColorScheme.Dark
    if scheme == Qt.ColorScheme.Unknown:
        dark = app.style().standardPalette().color(QPalette.ColorRole.Window).lightness() < 128
    app.setProperty("dark", dark if mode == "system" else mode == "dark")
    c = palette()
    colors = QPalette()
    for role, key in (("Window", "bg"), ("Base", "bg"), ("Text", "ink"), ("WindowText", "ink"),
                      ("Button", "rail"), ("ButtonText", "ink"), ("Highlight", "accent"),
                      ("HighlightedText", "inverse"), ("PlaceholderText", "faint")):
        colors.setColor(getattr(QPalette.ColorRole, role), QColor(c[key]))
    app.setPalette(colors)
    app.setStyleSheet(style(c))
    for w in app.allWidgets():
        if isinstance(w, QPushButton) and w.property("glyph"):
            decorate(w, w.property("glyph"), w.property("tone"), w.iconSize().width())
        w.update()


def init_theme(app, mode):
    app.setStyle("Fusion")
    apply_theme(mode)

    def changed(_):
        if app.property("appearance") == "system":
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda: apply_theme("system") if app.property("appearance") == "system" else None)

    app.styleHints().colorSchemeChanged.connect(changed)
