from __future__ import annotations

from typing import Any

from dotenv import set_key
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from backend.config import ENV_PATH, load_settings
from desktop.voice_controller import VoiceController
from desktop.widgets.cockpit_tab import CockpitTab
from desktop.widgets.knowledge_tab import KnowledgeTab
from desktop.widgets.mcp_dialog import MCPDialog
from desktop.widgets.models_tab import ModelsTab
from desktop.widgets.settings_tab import SettingsTab
from desktop.widgets.versions_tab import VersionsTab
from desktop.worker import AgentWorker


class MainWindow(QMainWindow):
    def __init__(self, force_offline: bool = False, auto_connect: bool = True) -> None:
        super().__init__()
        self.setWindowTitle("WingMind · 翼智 — 通用三维 CAD 智能体设计系统 (PyCatia)")
        self.resize(1460, 900)

        self.worker = AgentWorker(force_offline=force_offline, auto_connect=auto_connect)
        self.voice = VoiceController(self)
        self._build_ui()
        self._wire_signals()
        self.worker.start()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Top Status Bar ----
        topbar = QFrame()
        topbar.setObjectName("TopBar")
        tlay = QHBoxLayout(topbar)
        tlay.setContentsMargins(14, 8, 14, 8)
        tlay.setSpacing(10)

        brand = QLabel("✈️  <b>WingMind · 翼智</b> &nbsp;<span style='color:#62789d;font-size:11px;'>通用三维 CAD 智能体设计系统 (PyCatia)</span>")
        brand.setStyleSheet("font-size:15px;")
        tlay.addWidget(brand)
        tlay.addStretch(1)

        self.btn_import = QPushButton("📂 导入模型")
        self.btn_import.clicked.connect(self._on_import_clicked)

        self.pill_parts = QLabel("零件 0")
        self.pill_parts.setProperty("class", "Pill")
        self.pill_params = QLabel("参数 0")
        self.pill_params.setProperty("class", "Pill")
        self.pill_rules = QLabel("规则 0")
        self.pill_rules.setProperty("class", "Pill")
        self.pill_kb = QLabel("知识 0")
        self.pill_kb.setProperty("class", "Pill")
        self.pill_kg = QLabel("案例 0")
        self.pill_kg.setProperty("class", "Pill")
        self.pill_versions = QLabel("版本 0")
        self.pill_versions.setProperty("class", "Pill")
        self.pill_llm = QLabel("离线演示模式")
        self.pill_llm.setProperty("class", "PillWarn")
        self.pill_catia = QLabel("● CATIA 连接中…")
        self.pill_catia.setProperty("class", "PillWarn")

        self.btn_reconnect = QPushButton("重连 CATIA")
        self.btn_reconnect.clicked.connect(self._on_reconnect)

        for w in (
            self.btn_import,
            self.pill_parts,
            self.pill_params,
            self.pill_rules,
            self.pill_kb,
            self.pill_kg,
            self.pill_versions,
            self.pill_llm,
            self.pill_catia,
            self.btn_reconnect,
        ):
            tlay.addWidget(w)

        root.addWidget(topbar)

        # ---- Main Tabs ----
        self.tabs = QTabWidget()
        self.cockpit_tab = CockpitTab()
        self.models_tab = ModelsTab()
        self.knowledge_tab = KnowledgeTab()
        self.versions_tab = VersionsTab()
        self.settings_tab = SettingsTab()

        self.tabs.addTab(self.cockpit_tab, "🛫 设计驾驶舱")
        self.tabs.addTab(self.models_tab, "🧩 模型中心")
        self.tabs.addTab(self.knowledge_tab, "🕸️ 知识大脑")
        self.tabs.addTab(self.versions_tab, "🗂️ 版本历史")
        self.tabs.addTab(self.settings_tab, "⚙️ 设置")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self._toolbox: MCPDialog | None = None
        self.btn_mcp = QPushButton("MCP 工具箱")
        self.btn_mcp.clicked.connect(self._open_toolbox)
        self.tabs.setCornerWidget(self.btn_mcp, Qt.Corner.TopRightCorner)

        root.addWidget(self.tabs, 1)

    def _wire_signals(self) -> None:
        self.worker.status_updated.connect(self._on_status_updated)
        self.worker.toolbox_status.connect(self._set_catia_status)
        self.worker.event_received.connect(self._on_worker_event)
        self.worker.versions_loaded.connect(self.versions_tab.set_versions)
        self.worker.llm_tested.connect(self.settings_tab.handle_llm_test_result)
        self.worker.error_occurred.connect(self._on_error)

        self.cockpit_tab.query_submitted.connect(self.worker.send_query)
        self.cockpit_tab.decision_submitted.connect(
            lambda rid, act: self.worker.submit_decision(rid, act)
        )
        self.cockpit_tab.replan_requested.connect(
            lambda rid, feedback: self.worker.submit_decision(rid, "replan", feedback)
        )
        self.cockpit_tab.voice_record_toggled.connect(self.voice.toggle_recording)
        self.cockpit_tab.tts_toggled.connect(self._on_tts_toggled)
        self.cockpit_tab.tts_stop_requested.connect(self.voice.stop_speaking)

        self.voice.recording_changed.connect(self.cockpit_tab.set_recording_state)
        self.voice.asr_busy_changed.connect(self.cockpit_tab.set_asr_busy)
        self.voice.transcript_ready.connect(self.cockpit_tab.apply_transcript)
        self.voice.tts_speaking_changed.connect(self.cockpit_tab.set_tts_speaking)
        self.voice.voice_error.connect(self._on_error)

        self.models_tab.param_map_saved.connect(self.worker.refresh_status)
        self.models_tab.import_requested.connect(self._on_import_clicked)
        self.versions_tab.refresh_requested.connect(lambda: self.worker.list_versions(""))
        self.versions_tab.rollback_requested.connect(self.worker.rollback_version)
        self.settings_tab.settings_saved.connect(self._on_settings_saved)
        self.settings_tab.test_llm_requested.connect(self.worker.test_llm)
        self.settings_tab.test_tts_requested.connect(self.voice.test_tts)

    def _on_tab_changed(self, idx: int) -> None:
        w = self.tabs.widget(idx)
        if w is self.models_tab:
            self.models_tab.reload_catalog()
        elif w is self.knowledge_tab:
            self.knowledge_tab.refresh_all()
        elif w is self.versions_tab:
            self.worker.list_versions("")
            self.versions_tab.reload_history()
        elif w is self.settings_tab:
            self.settings_tab.load_from_env()

    def _on_tts_toggled(self, enabled: bool) -> None:
        if not ENV_PATH.exists():
            ENV_PATH.write_text("", encoding="utf-8")
        set_key(str(ENV_PATH), "WINGMIND_VOICE_TTS_ENABLED", "true" if enabled else "false")
        if not enabled:
            self.voice.stop_speaking()
        self.settings_tab.load_from_env()

    def _on_settings_saved(self) -> None:
        self.cockpit_tab.set_tts_checked(bool(load_settings().get("voice", {}).get("tts_enabled", True)))
        self.worker.refresh_status()

    def _on_reconnect(self) -> None:
        self.btn_reconnect.setEnabled(False)
        self.pill_catia.setText("● 连接中…")
        self.worker.connect_catia()

    def _on_status_updated(self, st: dict[str, Any]) -> None:
        self.btn_reconnect.setEnabled(True)
        counts = st.get("counts", {})
        self.pill_parts.setText(f"零件 {counts.get('parts', 0)}")
        self.pill_params.setText(f"参数 {counts.get('parameters', 0)}")
        self.pill_rules.setText(f"规则 {counts.get('rules', 0)}")
        self.pill_kb.setText(f"知识 {counts.get('knowledge', 0)}")
        self.pill_kg.setText(f"案例 {counts.get('kg_cases', 0)}")
        self.pill_versions.setText(f"版本 {counts.get('versions', 0)}")

        online = st.get("llm_mode") == "deepseek"
        self.pill_llm.setText(
            f"DeepSeek ({st.get('deepseek_model', 'deepseek-flash')})" if online else "离线演示模式"
        )
        self._set_pill_class(self.pill_llm, "PillOk" if online else "PillWarn")
        if online and not st.get("llm_key_configured", True):
            self.pill_llm.setText("DeepSeek 未配置密钥")
            self._set_pill_class(self.pill_llm, "PillWarn")

        self._set_catia_status(st.get("catia") or {})

    def _set_catia_status(self, status: dict) -> None:
        catia_ok = bool(status.get("connected"))
        self.pill_catia.setText("● CATIA 已连接 (PyCatia)" if catia_ok else "○ CATIA 未连接")
        self._set_pill_class(self.pill_catia, "PillOk" if catia_ok else "PillBad")

    def _open_toolbox(self) -> None:
        if self._toolbox is None:
            self._toolbox = MCPDialog(self.worker, self)
        self._toolbox.open()
        self._toolbox.refresh()

    def _set_pill_class(self, lbl: QLabel, cls_name: str) -> None:
        lbl.setProperty("class", cls_name)
        lbl.style().unpolish(lbl)
        lbl.style().polish(lbl)

    def _on_import_clicked(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(
            self,
            "导入外部 CATIA 零件 (.CATPart)",
            "",
            "CATIA Part (*.CATPart);;All Files (*)",
        )
        if not fpath:
            return
        self.cockpit_tab._append_chat("📂", "系统", f"正在导入外部模型 `{fpath}` 至受保护工作区并扫描参数…")
        self.worker.import_part(fpath)

    def _on_worker_event(self, evt: dict[str, Any]) -> None:
        self.cockpit_tab.handle_event(evt)
        etype = evt.get("type")
        if etype == "knowledge_hits":
            self.knowledge_tab.handle_knowledge_hits(evt)
        elif etype == "kg_updated":
            self.knowledge_tab.handle_kg_updated(evt)
        elif etype == "awaiting_approval":
            if bool(load_settings().get("voice", {}).get("tts_enabled", True)):
                self.voice.speak_text("方案已通过工艺审查，请在右侧确认是否写入 CATIA。")
        elif etype == "run_finished":
            self.versions_tab.reload_history()
            self.models_tab.reload_catalog()
            self.voice.speak_run_result(evt.get("state", {}))
        elif etype == "part_imported":
            res = evt.get("result", {})
            if res.get("ok"):
                self.models_tab.reload_catalog()
                if res.get("screenshot_path"):
                    self.cockpit_tab.show_imported_preview(res["part_name"], res["screenshot_path"])
                self.cockpit_tab._append_chat(
                    "✅",
                    "系统",
                    f"已导入零件 `{res.get('part_name')}`（可调参数 {res.get('editable_count', 0)} 个），"
                    "现在可以直接用自然语言查询或修改它的参数。",
                )
            else:
                QMessageBox.warning(self, "导入失败", str(res.get("error", "未知错误")))
        elif etype == "rollback_done":
            res = evt.get("result", {})
            if res.get("ok"):
                QMessageBox.information(
                    self,
                    "回滚成功",
                    f"{res.get('part_name')} 已回滚至版本 {res.get('rolled_back_to')}。",
                )

    def _on_error(self, msg: str) -> None:
        self.btn_reconnect.setEnabled(True)
        self.cockpit_tab._append_chat("⚠️", "系统提示", msg, is_user=False)

    def closeEvent(self, event: Any) -> None:
        self.voice.shutdown()
        if not self.worker.shutdown():
            event.ignore()
            self.setEnabled(False)
            self.setWindowTitle("翼智 · 正在等待当前操作结束")
            self.worker.finished.connect(self.close)
            if not self.worker.isRunning():
                QTimer.singleShot(0, self.close)
            return
        super().closeEvent(event)
