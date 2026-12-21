DARK_AVIATION_QSS = """
QMainWindow, QWidget {
    background-color: #070b14;
    color: #eef4ff;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QFrame#TopBar {
    background-color: #0b1222;
    border-bottom: 1px solid #253659;
}

QFrame.PanelCard {
    background-color: #0d1424;
    border: 1px solid #253659;
    border-radius: 10px;
}

QFrame.PanelHeader {
    background-color: #131d33;
    border-bottom: 1px solid #253659;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
}

QLabel.PanelTitle {
    color: #eef4ff;
    font-weight: 700;
    font-size: 13px;
    background: transparent;
}

QLabel.Pill {
    background-color: #131d33;
    border: 1px solid #253659;
    border-radius: 11px;
    padding: 3px 10px;
    color: #9bb0d3;
    font-size: 12px;
}

QLabel.PillOk {
    background-color: #0f291e;
    border: 1px solid #22c55e;
    border-radius: 11px;
    padding: 3px 10px;
    color: #86efac;
    font-size: 12px;
}

QLabel.PillWarn {
    background-color: #2b210a;
    border: 1px solid #f59e0b;
    border-radius: 11px;
    padding: 3px 10px;
    color: #fcd34d;
    font-size: 12px;
}

QLabel.PillBad {
    background-color: #2d1115;
    border: 1px solid #ef4444;
    border-radius: 11px;
    padding: 3px 10px;
    color: #fca5a5;
    font-size: 12px;
}

QTabWidget::pane {
    border: none;
    background-color: #070b14;
}

QTabBar::tab {
    background-color: #0d1424;
    color: #9bb0d3;
    border: 1px solid #253659;
    border-bottom: none;
    padding: 8px 18px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: #1b2945;
    color: #38bdf8;
    border-color: #38bdf8;
}

QTabBar::tab:hover:!selected {
    background-color: #131d33;
    color: #eef4ff;
}

QPushButton {
    background-color: #1b2945;
    color: #eef4ff;
    border: 1px solid #2c416b;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 500;
}

QPushButton:hover:enabled {
    border-color: #38bdf8;
    background-color: #223457;
}

QPushButton:disabled {
    opacity: 0.45;
    color: #62789d;
}

QPushButton#PrimaryBtn {
    background-color: #0284c7;
    border-color: #38bdf8;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover:enabled {
    background-color: #0369a1;
}

QPushButton#SuccessBtn {
    background-color: #15803d;
    border-color: #22c55e;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#AmberBtn {
    background-color: #b45309;
    border-color: #f59e0b;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#DangerBtn {
    background-color: #991b1b;
    border-color: #ef4444;
    color: #ffffff;
    font-weight: 600;
}

QPushButton.QuickChip {
    background-color: #131d33;
    border: 1px solid #253659;
    border-radius: 12px;
    padding: 4px 10px;
    font-size: 12px;
    color: #cfe0ff;
}
QPushButton.QuickChip:hover:enabled {
    border-color: #38bdf8;
    color: #38bdf8;
}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #070b14;
    color: #eef4ff;
    border: 1px solid #253659;
    border-radius: 6px;
    padding: 6px 9px;
}

QLineEdit:focus, QComboBox:focus, QTextEdit:focus {
    border-color: #38bdf8;
}

QListWidget, QTableWidget {
    background-color: #090e1a;
    color: #eef4ff;
    border: 1px solid #253659;
    border-radius: 6px;
    gridline-color: #1b2945;
}

QHeaderView::section {
    background-color: #131d33;
    color: #9bb0d3;
    padding: 6px;
    border: none;
    border-bottom: 1px solid #253659;
    border-right: 1px solid #1b2945;
    font-weight: 600;
}

QTableWidget::item:selected, QListWidget::item:selected {
    background-color: #1b2945;
    color: #38bdf8;
}

QFrame.FlowNode {
    background-color: #131d33;
    border: 1px solid #253659;
    border-radius: 7px;
}
QFrame.FlowNode[state="active"] {
    background-color: #0f2642;
    border: 1px solid #38bdf8;
}
QFrame.FlowNode[state="done"] {
    background-color: #0d261b;
    border: 1px solid #22c55e;
}
QFrame.FlowNode[state="rejected"] {
    background-color: #2b1116;
    border: 1px solid #ef4444;
}

QScrollBar:vertical {
    background: #090e1a;
    width: 8px;
}
QScrollBar::handle:vertical {
    background: #253659;
    border-radius: 4px;
    min-height: 20px;
}
"""
