from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from backend.config import load_settings, resolve_path


FLOW_NODES = [
    ("chief_router", "🧑‍✈️ 总设计师 · 意图路由"),
    ("librarian_context", "📚 知识专家 · RAG + 图谱检索"),
    ("query_answer", "📚 知识专家 · 查询答复"),
    ("chief_plan", "🧑‍✈️ 总设计师 · 方案 JSON"),
    ("process_review", "🛠️ 工艺审查官 · 规则校验"),
    ("human_review", "👤 设计工程师 · 人工确认"),
    ("modeler_execute", "🤖 建模师 · PyCatia 执行"),
    ("archivist_persist", "🗃️ 档案员 · 归档与图谱回写"),
]

from backend.engineering.wing_skin import SKIN_PROMPT

QUICK_PROMPTS = [
    ("放样生成翼段蒙皮", SKIN_PROMPT),
    ("🛞 多特征车轮", "生成一个汽车轮子"),
    ("🧩 轮组装配", "生成车轮总成，分别建模轮毂和轮胎，再同轴装配"),
    ("⚙️ 双槽皮带轮", "新建一个双槽皮带轮，外径120 mm，轴孔20 mm，轮缘宽30 mm，辐板上均布6个直径10 mm的减重孔"),
    ("⚙️ 环槽阶梯轴", "新建一个带环槽的阶梯轴，大端直径40 mm、大端长60 mm，小端直径26 mm、小端长50 mm，大端中部槽宽6 mm、槽深3 mm"),
    ("✨ 生成法兰盘(实体)", "新建一个法兰盘：外径 120 mm，厚 15 mm，中心孔 40 mm，分度圆 85 mm 均布 6 个直径 10 mm 螺栓孔"),
    ("✨ 生成NACA翼面(曲面)", "用 NACA 2412 翼型生成一段根弦 300 mm、梢弦 180 mm、展长 600 mm、后掠 15 度的机翼蒙皮，加厚 2 mm"),
    ("✨ 生成多孔翼肋(实体)", "新建一个带减轻孔的翼肋板：长 240 mm，宽 70 mm，厚 6 mm，均布 3 个直径 32 mm 减轻孔"),
    ("🛠️ 修改刚才生成零件", "把刚才生成零件的厚度改成 20 mm"),
    ("🚫 违规壁厚拦截", "把起落架翼肋的壁厚改成 0.5 mm"),
    ("⏪ 撤销上一步", "撤销上一步修改"),
    ("📚 查翼肋规范与相邻件", "起落架翼肋的壁厚规范是多少？有哪些相邻零件？"),
    ("🔍 查GSD加厚失败原因", "创成式曲面加厚失败的常见原因和修正方法是什么？"),
]


def _make_panel(title: str) -> tuple[QFrame, QVBoxLayout, QHBoxLayout]:
    card = QFrame()
    card.setProperty("class", "PanelCard")
    outer = QVBoxLayout(card)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)

    header = QFrame()
    header.setProperty("class", "PanelHeader")
    hbox = QHBoxLayout(header)
    hbox.setContentsMargins(10, 7, 10, 7)
    lbl = QLabel(title)
    lbl.setProperty("class", "PanelTitle")
    hbox.addWidget(lbl)
    hbox.addStretch(1)
    outer.addWidget(header)

    body = QWidget()
    vbox = QVBoxLayout(body)
    vbox.setContentsMargins(10, 10, 10, 10)
    vbox.setSpacing(8)
    outer.addWidget(body, 1)
    return card, vbox, hbox


class CockpitTab(QWidget):
    query_submitted = Signal(str)
    decision_submitted = Signal(str, str)  # run_id, action
    replan_requested = Signal(str, str)
    voice_record_toggled = Signal(bool)
    tts_toggled = Signal(bool)
    tts_stop_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._running = False
        self._is_recording = False
        self._current_run_id = ""
        self._pending_plan: dict[str, Any] | None = None
        self._current_review: dict[str, Any] | None = None
        self._before_img_path = str(resolve_path("workspace/previews/wing_iyi.png"))
        self._after_img_path = ""
        self._plan_view_path = ""
        self._preview_mode = "before"
        self._node_cards: dict[str, tuple[QFrame, QLabel, QLabel]] = {}
        self._quick_buttons: list[QPushButton] = []

        self._build_ui()
        self._refresh_preview_pixmap()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        main_split = QSplitter(Qt.Orientation.Horizontal)

        # ---- Left: Multi-Agent Chat ----
        chat_card, chat_body, chat_head = _make_panel("💬 多智能体协作台")
        self.voice_status_lbl = QLabel("")
        self.voice_status_lbl.setStyleSheet("color:#38bdf8;font-size:11px;")
        self.btn_tts_stop = QPushButton("⏹ 停止播报")
        self.btn_tts_stop.setVisible(False)
        self.btn_tts_stop.clicked.connect(self.tts_stop_requested.emit)
        self.btn_tts_toggle = QPushButton("🔊 播报")
        self.btn_tts_toggle.setCheckable(True)
        tts_on = bool(load_settings().get("voice", {}).get("tts_enabled", True))
        self.btn_tts_toggle.setChecked(tts_on)
        self.btn_tts_toggle.setToolTip("开启/关闭完成后自动语音播报")
        self.btn_tts_toggle.toggled.connect(self._on_tts_btn_toggled)
        self._update_tts_toggle_style(tts_on)

        self.chat_status_lbl = QLabel("就绪")
        self.chat_status_lbl.setStyleSheet("color: #62789d; font-size: 11px;")
        chat_head.addWidget(self.voice_status_lbl)
        chat_head.addWidget(self.btn_tts_stop)
        chat_head.addWidget(self.btn_tts_toggle)
        chat_head.addWidget(self.chat_status_lbl)

        quick_grid = QGridLayout()
        quick_grid.setSpacing(5)
        for idx, (label, prompt) in enumerate(QUICK_PROMPTS):
            btn = QPushButton(label)
            btn.setProperty("class", "QuickChip")
            btn.setToolTip(prompt)
            btn.clicked.connect(lambda _=False, p=prompt: self._on_send(p))
            if idx == 0:
                quick_grid.addWidget(btn, 0, 0, 1, 2)
            else:
                quick_grid.addWidget(btn, (idx - 1) // 2 + 1, (idx - 1) % 2)
            self._quick_buttons.append(btn)
        chat_body.addLayout(quick_grid)

        self.chat_view = QTextBrowser()
        self.chat_view.setOpenExternalLinks(False)
        self.chat_view.setHtml(
            "<div style='color:#9bb0d3;line-height:1.6;'>"
            "欢迎使用 <b>WingMind · 翼智</b> 原生桌面驾驶舱。<br>"
            "点击上方快捷按钮，或输入自然语言查询、修改动力翼段零件参数。"
            "</div>"
        )
        chat_body.addWidget(self.chat_view, 1)

        input_row = QHBoxLayout()
        self.mic_btn = QPushButton("🎙️ 说话")
        self.mic_btn.setToolTip("点击开始语音录入，再次点击结束并识别（Faster-Whisper 中文识别）")
        self.mic_btn.clicked.connect(self._on_mic_clicked)
        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText("输入或语音说出指令，例如：把起落架翼肋的壁厚改成 8 mm")
        self.chat_input.returnPressed.connect(lambda: self._on_send(self.chat_input.text()))
        self.send_btn = QPushButton("发送")
        self.send_btn.setObjectName("PrimaryBtn")
        self.send_btn.clicked.connect(lambda: self._on_send(self.chat_input.text()))
        input_row.addWidget(self.mic_btn)
        input_row.addWidget(self.chat_input, 1)
        input_row.addWidget(self.send_btn)
        chat_body.addLayout(input_row)
        main_split.addWidget(chat_card)

        # ---- Center: Preview & Parameter Diff ----
        center_split = QSplitter(Qt.Orientation.Vertical)

        vp_card, vp_body, vp_head = _make_panel("🛩️ CATIA 模型视口联动")
        self.btn_before_img = QPushButton("修改前")
        self.btn_before_img.clicked.connect(lambda: self._set_preview_mode("before"))
        self.btn_after_img = QPushButton("修改后")
        self.btn_after_img.clicked.connect(lambda: self._set_preview_mode("after"))
        self.btn_before_img.setVisible(False)
        self.btn_after_img.setVisible(False)
        vp_head.addWidget(self.btn_before_img)
        vp_head.addWidget(self.btn_after_img)
        self.btn_plan_view = QPushButton("俯视核对")
        self.btn_plan_view.clicked.connect(lambda: self._set_preview_mode("plan"))
        self.btn_plan_view.hide()
        vp_head.addWidget(self.btn_plan_view)

        self.preview_badge = QLabel("整翼装配体快照")
        self.preview_badge.setStyleSheet("color:#38bdf8;font-size:11px;font-weight:600;")
        vp_body.addWidget(self.preview_badge)

        self.preview_lbl = QLabel("暂无预览图")
        self.preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_lbl.setMinimumHeight(220)
        self.preview_lbl.setStyleSheet(
            "background-color:#090e1a;border:1px solid #1b2945;border-radius:6px;"
        )
        vp_body.addWidget(self.preview_lbl, 1)
        center_split.addWidget(vp_card)

        diff_card, diff_body, diff_head = _make_panel("📊 参数变更与质量对比")
        self.delta_summary_lbl = QLabel("等待参数修改执行…")
        self.delta_summary_lbl.setStyleSheet("color:#22c55e;font-size:11px;")
        diff_head.addWidget(self.delta_summary_lbl)

        self.diff_table = QTableWidget(0, 5)
        self.diff_table.setHorizontalHeaderLabels(["参数", "CATIA 路径", "修改前", "修改后", "单位"])
        self.diff_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.diff_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.diff_table.verticalHeader().setVisible(False)
        diff_body.addWidget(self.diff_table)
        center_split.addWidget(diff_card)
        center_split.setSizes([380, 220])
        main_split.addWidget(center_split)

        # ---- Right: LangGraph Flow & Review Card ----
        flow_card, flow_body, flow_head = _make_panel("🧠 LangGraph 协同状态流")
        self.run_id_lbl = QLabel("-")
        self.run_id_lbl.setStyleSheet("color:#62789d;font-size:11px;")
        flow_head.addWidget(self.run_id_lbl)

        for nid, label in FLOW_NODES:
            row = QFrame()
            row.setProperty("class", "FlowNode")
            row.setProperty("state", "idle")
            rlay = QHBoxLayout(row)
            rlay.setContentsMargins(9, 6, 9, 6)
            left = QVBoxLayout()
            left.setSpacing(1)
            t_lbl = QLabel(label)
            t_lbl.setStyleSheet("font-weight:600;background:transparent;")
            d_lbl = QLabel("待命中")
            d_lbl.setStyleSheet("color:#9bb0d3;font-size:11px;background:transparent;")
            left.addWidget(t_lbl)
            left.addWidget(d_lbl)
            s_lbl = QLabel("○")
            s_lbl.setStyleSheet("font-size:11px;background:transparent;")
            rlay.addLayout(left, 1)
            rlay.addWidget(s_lbl)
            flow_body.addWidget(row)
            self._node_cards[nid] = (row, d_lbl, s_lbl)

        # Review / Human approval card
        self.review_box = QFrame()
        self.review_box.setProperty("class", "PanelCard")
        self.review_box.setVisible(False)
        rev_lay = QVBoxLayout(self.review_box)
        rev_lay.setContentsMargins(10, 10, 10, 10)
        rev_lay.setSpacing(6)
        self.review_title = QLabel("⚖️ 工艺审查会审卡")
        self.review_title.setStyleSheet("font-weight:700;")
        self.review_detail = QLabel("")
        self.review_detail.setWordWrap(True)
        self.review_detail.setStyleSheet("color:#cfe0ff;font-size:12px;")
        rev_lay.addWidget(self.review_title)
        rev_lay.addWidget(self.review_detail)

        btn_row = QHBoxLayout()
        self.btn_approve = QPushButton("✅ 确认写入 CATIA")
        self.btn_approve.setObjectName("SuccessBtn")
        self.btn_approve.clicked.connect(self._on_approve)
        self.btn_replan = QPushButton("调整方案")
        self.btn_replan.clicked.connect(self._on_replan)
        self.btn_replan.hide()
        self.btn_suggest = QPushButton("💡 一键采用建议值")
        self.btn_suggest.setObjectName("AmberBtn")
        self.btn_suggest.clicked.connect(self._on_apply_suggestion)
        self.btn_reject = QPushButton("✖ 取消")
        self.btn_reject.setObjectName("DangerBtn")
        self.btn_reject.clicked.connect(self._on_reject)
        btn_row.addWidget(self.btn_approve)
        btn_row.addWidget(self.btn_replan)
        btn_row.addWidget(self.btn_suggest)
        btn_row.addWidget(self.btn_reject)
        rev_lay.addLayout(btn_row)
        flow_body.addWidget(self.review_box)
        flow_body.addStretch(1)
        main_split.addWidget(flow_card)

        main_split.setSizes([360, 560, 340])
        root.addWidget(main_split, 1)

        # ---- Bottom: Live MCP Console ----
        mcp_card, mcp_body, mcp_head = _make_panel("📜 CATIA MCP Server 工具调用流 (stdio · PyCatia)")
        mcp_card.setMaximumHeight(165)
        clear_btn = QPushButton("清空")
        clear_btn.clicked.connect(lambda: self.mcp_table.setRowCount(0))
        mcp_head.addWidget(clear_btn)

        self.mcp_table = QTableWidget(0, 5)
        self.mcp_table.setHorizontalHeaderLabels(["时间", "工具", "状态", "耗时", "摘要"])
        self.mcp_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.mcp_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.mcp_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.mcp_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.mcp_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.mcp_table.verticalHeader().setVisible(False)
        mcp_body.setContentsMargins(6, 6, 6, 6)
        mcp_body.addWidget(self.mcp_table)
        root.addWidget(mcp_card)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._refresh_preview_pixmap()

    def _set_running(self, val: bool) -> None:
        self._running = val
        self.send_btn.setEnabled(not val)
        self.chat_input.setEnabled(not val)
        self.mic_btn.setEnabled(not val)
        for b in self._quick_buttons:
            b.setEnabled(not val)
        self.chat_status_lbl.setText("协同推演中…" if val else "就绪")

    # ---- Voice Interaction Controls ----

    def _on_mic_clicked(self) -> None:
        self.voice_record_toggled.emit(not self._is_recording)

    def _on_tts_btn_toggled(self, checked: bool) -> None:
        self._update_tts_toggle_style(checked)
        self.tts_toggled.emit(checked)

    def _update_tts_toggle_style(self, checked: bool) -> None:
        self.btn_tts_toggle.setText("🔊 播报" if checked else "🔇 静音")
        if checked:
            self.btn_tts_toggle.setStyleSheet("padding:3px 8px;font-size:11px;border-color:#0284c7;color:#38bdf8;")
        else:
            self.btn_tts_toggle.setStyleSheet("padding:3px 8px;font-size:11px;color:#62789d;")

    def set_tts_checked(self, checked: bool) -> None:
        self.btn_tts_toggle.blockSignals(True)
        self.btn_tts_toggle.setChecked(checked)
        self._update_tts_toggle_style(checked)
        self.btn_tts_toggle.blockSignals(False)

    def set_recording_state(self, recording: bool, elapsed_sec: float = 0.0, level: float = 0.0) -> None:
        self._is_recording = recording
        if recording:
            secs = int(elapsed_sec)
            bars = "▮" * max(1, min(5, int(level * 5) + 1))
            self.mic_btn.setText(f"⏹ {secs:02d}s")
            self.mic_btn.setStyleSheet("background-color:#991b1b;border-color:#ef4444;color:#ffffff;font-weight:700;")
            self.voice_status_lbl.setText(f"🎙️ 录音中 {bars}")
        else:
            self.mic_btn.setText("🎙️ 说话")
            self.mic_btn.setStyleSheet("")
            if "录音中" in self.voice_status_lbl.text():
                self.voice_status_lbl.setText("")

    def set_asr_busy(self, busy: bool, msg: str = "") -> None:
        self.mic_btn.setEnabled(not busy and not self._running)
        self.voice_status_lbl.setText(msg if busy else "")

    def apply_transcript(self, text: str, auto_send: bool) -> None:
        self.chat_input.setText(text)
        if auto_send and not self._running:
            self._on_send(text)

    def set_tts_speaking(self, speaking: bool) -> None:
        self.btn_tts_stop.setVisible(speaking)
        if speaking:
            self.voice_status_lbl.setText("🔊 语音播报中…")
        elif "语音播报" in self.voice_status_lbl.text():
            self.voice_status_lbl.setText("")

    def _on_send(self, text: str) -> None:
        q = text.strip()
        if not q or self._running:
            return
        self.chat_input.clear()
        self._reset_run_ui()
        self._set_running(True)
        self._append_chat("🧑", "用户", q, is_user=True)
        self.query_submitted.emit(q)

    def _reset_run_ui(self) -> None:
        self._plan_view_path = ""
        self.btn_plan_view.hide()
        self.btn_replan.hide()
        for nid, (row, d_lbl, s_lbl) in self._node_cards.items():
            row.setProperty("state", "idle")
            row.style().unpolish(row)
            row.style().polish(row)
            d_lbl.setText("待命中")
            s_lbl.setText("○")
        self.review_box.setVisible(False)
        self._current_review = None
        self._pending_plan = None

    def _append_chat(self, avatar: str, name: str, content: str, is_user: bool = False) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        bg = "#0f2544" if is_user else "#131d33"
        border = "#1d4ed8" if is_user else "#253659"
        esc = (
            content.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("\n", "<br>")
        )
        html = (
            f"<div style='background:{bg};border:1px solid {border};border-radius:8px;"
            f"padding:8px 10px;margin-bottom:8px;'>"
            f"<div style='color:#9bb0d3;font-size:11px;margin-bottom:4px;'>"
            f"{avatar} <b>{name}</b> &nbsp; <span style='color:#62789d'>{ts}</span></div>"
            f"<div style='color:#eef4ff;line-height:1.5;'>{esc}</div></div>"
        )
        self.chat_view.append(html)

    def _set_preview_mode(self, mode: str) -> None:
        self._preview_mode = mode
        self._refresh_preview_pixmap()

    def _refresh_preview_pixmap(self) -> None:
        target = self._after_img_path if (self._preview_mode == "after" and self._after_img_path) else self._before_img_path
        if self._preview_mode == "plan" and self._plan_view_path:
            target = self._plan_view_path
        if target and Path(target).exists():
            pm = QPixmap(target)
            if not pm.isNull():
                scaled = pm.scaled(
                    self.preview_lbl.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.preview_lbl.setPixmap(scaled)
                self.preview_badge.setText(
                    "沿 Z 轴俯视 · 核对通孔与轮廓" if target == self._plan_view_path else
                    "CATIA 重建结果"
                    if self._preview_mode == "after" and self._after_img_path
                    else f"当前 / 修改前快照: {Path(target).name}"
                )
                return
        self.preview_lbl.setText("暂无预览图")

    def show_imported_preview(self, part_name: str, img_path: str) -> None:
        self.btn_plan_view.hide()
        self._plan_view_path = ""
        self._before_img_path = img_path
        self._after_img_path = ""
        self._preview_mode = "before"
        self.btn_before_img.setVisible(False)
        self.btn_after_img.setVisible(False)
        self._refresh_preview_pixmap()
        self.preview_badge.setText(f"已导入零件快照: {part_name}")

    def _on_approve(self) -> None:
        if not self._current_run_id:
            return
        self._set_running(True)
        self.btn_replan.hide()
        self.btn_approve.setVisible(False)
        self.btn_reject.setVisible(False)
        self.decision_submitted.emit(self._current_run_id, "approve")

    def _on_replan(self) -> None:
        if self._running or not self._current_run_id:
            return
        feedback, ok = QInputDialog.getMultiLineText(self, "调整方案", "希望保留或修改哪些特征？")
        if ok and feedback.strip():
            self._set_running(True)
            self.review_box.hide()
            self._append_chat("🧑", "调整意见", feedback.strip(), is_user=True)
            self.replan_requested.emit(self._current_run_id, feedback.strip())

    def _on_reject(self) -> None:
        if not self._current_run_id:
            return
        self._set_running(True)
        self.btn_replan.hide()
        self.btn_approve.setVisible(False)
        self.btn_reject.setVisible(False)
        self.decision_submitted.emit(self._current_run_id, "reject")

    def _on_apply_suggestion(self) -> None:
        if not self._current_review:
            return
        parts_txt = []
        for iss in self._current_review.get("issues", []):
            if iss.get("suggestion") is not None:
                parts_txt.append(f"{iss['parameter']} 改成 {iss['suggestion']}")
        part = (self._pending_plan or {}).get("part") or "gear_rib"
        if parts_txt:
            self._on_send(f"把 {part} 的 {'，'.join(parts_txt)}")

    def handle_event(self, evt: dict[str, Any]) -> None:
        etype = evt.get("type")
        if etype == "run_started":
            self._current_run_id = evt.get("run_id", "")
            self.run_id_lbl.setText(self._current_run_id[-6:] if self._current_run_id else "-")
        elif etype == "node_state":
            nid = evt.get("node", "")
            if nid in self._node_cards:
                row, d_lbl, s_lbl = self._node_cards[nid]
                st = evt.get("status", "idle")
                row.setProperty("state", st)
                row.style().unpolish(row)
                row.style().polish(row)
                d_lbl.setText(evt.get("detail", ""))
                s_lbl.setText(
                    "⏳" if st == "active" else ("✅" if st == "done" else ("❌" if st == "rejected" else "○"))
                )
        elif etype == "role_message":
            self._append_chat(
                evt.get("avatar", "🤖"),
                evt.get("name", "Agent"),
                evt.get("content", ""),
                is_user=False,
            )
        elif etype == "review_card":
            rev = evt.get("review", {})
            self._current_review = rev
            self._pending_plan = evt.get("plan")
            passed = bool(rev.get("passed"))
            self.review_box.setVisible(True)
            if passed:
                self.review_title.setText(
                    f"⚖️ 工艺审查会审卡 — ✅ 通过 ({rev.get('passed_count')}/{rev.get('total_count')})"
                )
                self.review_detail.setText("全部白名单与工艺规则检查通过。")
                self.btn_suggest.setVisible(False)
            else:
                issues = rev.get("issues", [])
                self.review_title.setText(f"⚖️ 工艺审查会审卡 — ❌ 拦截 ({len(issues)} 项)")
                lines = []
                has_sugg = False
                for iss in issues:
                    msg = f"• [{iss.get('rule_id')}] {iss.get('message')}"
                    if iss.get("suggestion") is not None:
                        has_sugg = True
                        msg += f"\n   建议值：{iss.get('suggestion')}"
                    lines.append(msg)
                self.review_detail.setText("\n".join(lines))
                self.btn_suggest.setVisible(has_sugg and (self._pending_plan or {}).get("intent") == "modify")
            self.btn_approve.setVisible(False)
            self.btn_reject.setVisible(False)
        elif etype == "awaiting_approval":
            self._pending_plan = evt.get("plan")
            self.btn_replan.setVisible(
                self._pending_plan.get("intent") == "create_solid" and self._pending_plan.get("source") == "deepseek"
            )
            self.review_box.setVisible(True)
            self.btn_approve.setVisible(True)
            self.btn_reject.setVisible(True)
            self.btn_suggest.setVisible(False)
            self._set_running(False)
            self.chat_status_lbl.setText("等待人工确认")
        elif etype == "exec_result":
            res = evt.get("exec_result", {})
            arts = evt.get("artifacts", {})
            self._plan_view_path = res.get("visual_review", {}).get("top_path", "")
            self.btn_plan_view.setVisible(bool(self._plan_view_path))
            self.btn_after_img.setText("建模结果" if res.get("builder") else "修改后")
            if arts.get("before_screenshot_path"):
                self._before_img_path = arts["before_screenshot_path"]
                self.btn_before_img.setVisible(True)
            if arts.get("after_screenshot_path"):
                self._after_img_path = arts["after_screenshot_path"]
                self.btn_after_img.setVisible(True)
                self._preview_mode = "after"
            self._refresh_preview_pixmap()

            if res.get("ok") and res.get("builder") in ("solid", "gsd_surface", "assembly"):
                meas = res.get("measure", {})
                self.delta_summary_lbl.setText(
                    f"新生成 `{res.get('part_name')}` ｜ 体积 {meas.get('volume_cm3')} cm³ ｜ 估算质量 {meas.get('mass_g')} g"
                )
                if res.get("chain_summary", {}).get("solidify") == "surface_only":
                    self.delta_summary_lbl.setText(f"{res['part_name']} · 曲面已生成（未加厚）")
                pm_rows = res.get("param_map") or []
                if res.get("builder") == "assembly":
                    pm_rows = [{**pm, "display_name": part["part_name"] + " · " + pm["display_name"]}
                               for part in res["components"] for pm in part.get("param_map", [])]
                self.diff_table.setRowCount(len(pm_rows))
                for r_idx, pm in enumerate(pm_rows):
                    self.diff_table.setItem(r_idx, 0, QTableWidgetItem(str(pm.get("display_name", ""))))
                    self.diff_table.setItem(r_idx, 1, QTableWidgetItem(str(pm.get("catia_name", ""))))
                    self.diff_table.setItem(r_idx, 2, QTableWidgetItem("-"))
                    val_it = QTableWidgetItem(str(pm.get("default_value", "")))
                    val_it.setForeground(QColor("#22c55e"))
                    self.diff_table.setItem(r_idx, 3, val_it)
                    self.diff_table.setItem(r_idx, 4, QTableWidgetItem(str(pm.get("unit", ""))))
            elif res.get("ok") and res.get("semantic_changes"):
                self.delta_summary_lbl.setText(
                    f"版本 {res.get('version_id')} ｜ Δ质量 {res.get('mass_delta_g')} g ｜ Δ体积 {res.get('volume_delta_cm3')} cm³"
                )
                changes = res["semantic_changes"]
                self.diff_table.setRowCount(len(changes))
                for r_idx, (sname, ch) in enumerate(changes.items()):
                    self.diff_table.setItem(r_idx, 0, QTableWidgetItem(ch.get("display_name", sname)))
                    self.diff_table.setItem(r_idx, 1, QTableWidgetItem(ch.get("catia_name", "")))
                    self.diff_table.setItem(r_idx, 2, QTableWidgetItem(str(ch.get("before"))))
                    after_it = QTableWidgetItem(str(ch.get("after")))
                    after_it.setForeground(QColor("#38bdf8"))
                    self.diff_table.setItem(r_idx, 3, after_it)
                    self.diff_table.setItem(r_idx, 4, QTableWidgetItem(ch.get("unit", "")))
        elif etype == "run_finished":
            st = evt.get("state", {})
            arts = st.get("artifacts", {})
            if arts.get("before_screenshot_path"):
                self._before_img_path = arts["before_screenshot_path"]
                self.btn_before_img.setVisible(True)
            if arts.get("after_screenshot_path"):
                self._after_img_path = arts["after_screenshot_path"]
                self.btn_after_img.setVisible(True)
                self._preview_mode = "after"
            self._refresh_preview_pixmap()
            self._set_running(False)
        elif etype == "mcp_call":
            self.mcp_table.insertRow(0)
            self.mcp_table.setItem(0, 0, QTableWidgetItem(evt.get("timestamp", "")))
            t_it = QTableWidgetItem(evt.get("tool", ""))
            t_it.setForeground(QColor("#38bdf8"))
            self.mcp_table.setItem(0, 1, t_it)
            ok = bool(evt.get("ok"))
            st_it = QTableWidgetItem("OK" if ok else "FAIL")
            st_it.setForeground(QColor("#22c55e" if ok else "#ef4444"))
            self.mcp_table.setItem(0, 2, st_it)
            self.mcp_table.setItem(0, 3, QTableWidgetItem(f"{evt.get('duration_ms', 0)}ms"))
            self.mcp_table.setItem(0, 4, QTableWidgetItem(evt.get("summary", "")))
            if self.mcp_table.rowCount() > 100:
                self.mcp_table.removeRow(100)
