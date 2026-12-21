from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from backend.config import load_settings, resolve_path


class VersionsTab(QWidget):
    rollback_requested = Signal(str, str)  # part_name, version_id
    refresh_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build_ui()
        self.reload_history()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        split = QSplitter(Qt.Orientation.Horizontal)

        # Left: Version Timeline
        left_w = QWidget()
        left_lay = QVBoxLayout(left_w)
        top_l = QHBoxLayout()
        top_l.addWidget(QLabel("<b>🗂️ 零件修改版本时间线</b>"))
        top_l.addStretch(1)
        btn_ref = QPushButton("刷新")
        btn_ref.clicked.connect(self._on_refresh)
        top_l.addWidget(btn_ref)
        left_lay.addLayout(top_l)

        self.ver_table = QTableWidget(0, 6)
        self.ver_table.setHorizontalHeaderLabels(["时间", "零件", "版本", "说明", "Δ质量(g)", "操作"])
        self.ver_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.ver_table.verticalHeader().setVisible(False)
        left_lay.addWidget(self.ver_table, 1)
        split.addWidget(left_w)

        # Right: Agent Run History
        right_w = QWidget()
        right_lay = QVBoxLayout(right_w)
        right_lay.addWidget(QLabel("<b>📝 智能体运行记录</b>"))
        self.hist_browser = QTextBrowser()
        right_lay.addWidget(self.hist_browser, 1)
        split.addWidget(right_w)

        split.setSizes([600, 480])
        root.addWidget(split)

    def _on_refresh(self) -> None:
        self.refresh_requested.emit()
        self.reload_history()

    def set_versions(self, versions: list[dict[str, Any]]) -> None:
        self.ver_table.setRowCount(len(versions))
        for r, v in enumerate(versions):
            pname = str(v.get("part_name", ""))
            vid = str(v.get("version_id", ""))
            self.ver_table.setItem(r, 0, QTableWidgetItem(str(v.get("created_at", ""))))
            self.ver_table.setItem(r, 1, QTableWidgetItem(pname))
            self.ver_table.setItem(r, 2, QTableWidgetItem(vid))
            self.ver_table.setItem(r, 3, QTableWidgetItem(str(v.get("reason", ""))))
            self.ver_table.setItem(r, 4, QTableWidgetItem(str(v.get("mass_delta_g", 0))))
            btn = QPushButton("回滚到此版")
            btn.setObjectName("AmberBtn")
            btn.clicked.connect(lambda _=False, p=pname, ver=vid: self.rollback_requested.emit(p, ver))
            self.ver_table.setCellWidget(r, 5, btn)

    def reload_history(self) -> None:
        settings = load_settings()
        hdir = resolve_path(settings["paths"]["history_dir"])
        blocks: list[str] = []
        if hdir.exists():
            for f in sorted(hdir.glob("*.json"), reverse=True)[:40]:
                try:
                    h = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    continue
                part = (h.get("target") or {}).get("part") or "-"
                ans = (
                    str(h.get("answer", ""))
                    .replace("&", "&amp;")
                    .replace("<", "&lt;")
                    .replace(">", "&gt;")
                    .replace("\n", "<br>")
                )
                blocks.append(
                    f"<div style='background:#131d33;border:1px solid #253659;border-radius:8px;"
                    f"padding:8px 10px;margin-bottom:8px;'>"
                    f"<div style='color:#9bb0d3;font-size:11px;'>"
                    f"<b>{h.get('intent')}</b> · {part} · {h.get('llm_mode')} &nbsp;|&nbsp; {h.get('saved_at', '')}"
                    f"</div>"
                    f"<div style='color:#38bdf8;margin:4px 0;'>需求：{h.get('user_query', '')}</div>"
                    f"<div style='color:#eef4ff;font-size:12px;'>{ans}</div></div>"
                )
        self.hist_browser.setHtml("".join(blocks) or "<span style='color:#62789d'>暂无运行记录</span>")
