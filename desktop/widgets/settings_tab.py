from __future__ import annotations

from typing import Any

from dotenv import set_key
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from backend.config import ENV_PATH, load_settings


class SettingsTab(QWidget):
    settings_saved = Signal()
    test_llm_requested = Signal()
    test_tts_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build_ui()
        self.load_from_env()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        card = QFrame()
        card.setProperty("class", "PanelCard")
        card.setMaximumWidth(720)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(14)

        title = QLabel("⚙️ 系统与大模型配置")
        title.setStyleSheet("font-size:15px;font-weight:700;")
        lay.addWidget(title)

        form = QFormLayout()
        form.setSpacing(12)

        self.mode_badge = QLabel("离线演示模式")
        self.mode_badge.setProperty("class", "PillWarn")
        form.addRow("当前模式", self.mode_badge)

        self.api_key_input = QLineEdit()
        self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("DeepSeek API Key", self.api_key_input)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.addItems(["deepseek-flash", "deepseek-v4-pro"])
        form.addRow("DeepSeek 模型", self.model_combo)

        self.chk_demo_mode = QCheckBox("启用离线演示模式（不调用云端 API，不消耗额度）")
        form.addRow("离线演示模式", self.chk_demo_mode)

        self.chk_human_approval = QCheckBox("写入 CATIA 前暂停等待人工确认")
        form.addRow("人在回路确认", self.chk_human_approval)

        self.spin_retries = QSpinBox()
        self.spin_retries.setRange(1, 10)
        self.spin_retries.setMaximumWidth(100)
        form.addRow("最大重试轮次", self.spin_retries)

        lay.addLayout(form)

        btn_row = QHBoxLayout()
        self.btn_save = QPushButton("💾 保存配置到 .env")
        self.btn_save.setObjectName("PrimaryBtn")
        self.btn_save.clicked.connect(self._save)

        self.btn_test = QPushButton("🔌 测试 DeepSeek 连通性")
        self.btn_test.clicked.connect(self._on_test_clicked)

        self.msg_lbl = QLabel("")
        btn_row.addWidget(self.btn_save)
        btn_row.addWidget(self.btn_test)
        btn_row.addWidget(self.msg_lbl, 1)
        lay.addLayout(btn_row)

        outer.addWidget(card)

        # ---- Voice Settings Card ----
        vcard = QFrame()
        vcard.setProperty("class", "PanelCard")
        vcard.setMaximumWidth(720)
        vlay = QVBoxLayout(vcard)
        vlay.setContentsMargins(18, 18, 18, 18)
        vlay.setSpacing(12)

        vtitle = QLabel("🎙️ 语音交互配置 (Faster-Whisper + Edge-TTS)")
        vtitle.setStyleSheet("font-size:15px;font-weight:700;")
        vlay.addWidget(vtitle)

        vform = QFormLayout()
        vform.setSpacing(10)

        self.chk_tts_enabled = QCheckBox("任务完成后自动语音播报结果")
        vform.addRow("语音播报", self.chk_tts_enabled)

        self.chk_voice_auto_send = QCheckBox("语音识别完成后自动发送指令")
        vform.addRow("自动发送", self.chk_voice_auto_send)

        self.tts_engine_combo = QComboBox()
        self.tts_engine_combo.addItems(["edge-tts", "sapi"])
        vform.addRow("TTS 播报引擎", self.tts_engine_combo)

        self.tts_voice_combo = QComboBox()
        self.tts_voice_combo.setEditable(True)
        self.tts_voice_combo.addItems(
            ["zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural", "zh-CN-YunjianNeural"]
        )
        vform.addRow("Edge-TTS 音色", self.tts_voice_combo)

        self.whisper_model_combo = QComboBox()
        self.whisper_model_combo.addItems(["base", "tiny", "small"])
        vform.addRow("Whisper 识别模型", self.whisper_model_combo)

        vlay.addLayout(vform)

        vbtn_row = QHBoxLayout()
        btn_save_v = QPushButton("💾 保存配置到 .env")
        btn_save_v.setObjectName("PrimaryBtn")
        btn_save_v.clicked.connect(self._save)
        self.btn_test_tts = QPushButton("🔊 测试语音播报")
        self.btn_test_tts.clicked.connect(self.test_tts_requested.emit)
        vbtn_row.addWidget(btn_save_v)
        vbtn_row.addWidget(self.btn_test_tts)
        vbtn_row.addStretch(1)
        vlay.addLayout(vbtn_row)

        outer.addWidget(vcard)
        outer.addStretch(1)

    def load_from_env(self) -> None:
        s = load_settings()
        llm = s.get("llm", {})
        key = (llm.get("api_key") or "").strip()
        masked = (key[:6] + "***" + key[-4:]) if len(key) >= 12 else ("***" if key else "")
        self.api_key_input.clear()
        self.api_key_input.setPlaceholderText(f"已配置: {masked}" if masked else "sk-...")
        self.model_combo.setCurrentText(llm.get("model", "deepseek-flash"))
        demo = bool(llm.get("demo_mode", True))
        self.chk_demo_mode.setChecked(demo)
        self.chk_human_approval.setChecked(bool(s.get("agent", {}).get("require_human_approval", True)))
        self.spin_retries.setValue(int(s.get("agent", {}).get("max_retries", 3)))

        voice = s.get("voice", {})
        self.chk_tts_enabled.setChecked(bool(voice.get("tts_enabled", True)))
        self.chk_voice_auto_send.setChecked(bool(voice.get("auto_send", True)))
        self.tts_engine_combo.setCurrentText(str(voice.get("tts_engine", "edge-tts")))
        self.tts_voice_combo.setCurrentText(str(voice.get("tts_voice", "zh-CN-XiaoxiaoNeural")))
        self.whisper_model_combo.setCurrentText(str(voice.get("whisper_model", "base")))

        self._update_mode_badge(bool(key) and not demo)

    def _update_mode_badge(self, online: bool) -> None:
        self.mode_badge.setText("DeepSeek 在线模式" if online else (
            "离线演示模式" if self.chk_demo_mode.isChecked() else "DeepSeek 未配置密钥"
        ))
        self.mode_badge.setProperty("class", "PillOk" if online else "PillWarn")
        self.mode_badge.style().unpolish(self.mode_badge)
        self.mode_badge.style().polish(self.mode_badge)

    def _save(self) -> None:
        if not ENV_PATH.exists():
            ENV_PATH.write_text("", encoding="utf-8")
        new_key = self.api_key_input.text().strip()
        if new_key:
            set_key(str(ENV_PATH), "DEEPSEEK_API_KEY", new_key)
        set_key(str(ENV_PATH), "DEEPSEEK_MODEL", self.model_combo.currentText().strip() or "deepseek-flash")
        set_key(str(ENV_PATH), "WINGMIND_DEMO_MODE", "true" if self.chk_demo_mode.isChecked() else "false")
        set_key(
            str(ENV_PATH),
            "WINGMIND_REQUIRE_HUMAN_APPROVAL",
            "true" if self.chk_human_approval.isChecked() else "false",
        )
        set_key(str(ENV_PATH), "WINGMIND_MAX_RETRIES", str(self.spin_retries.value()))
        set_key(
            str(ENV_PATH),
            "WINGMIND_VOICE_TTS_ENABLED",
            "true" if self.chk_tts_enabled.isChecked() else "false",
        )
        set_key(
            str(ENV_PATH),
            "WINGMIND_VOICE_AUTO_SEND",
            "true" if self.chk_voice_auto_send.isChecked() else "false",
        )
        set_key(str(ENV_PATH), "WINGMIND_VOICE_TTS_ENGINE", self.tts_engine_combo.currentText())
        set_key(str(ENV_PATH), "WINGMIND_VOICE_TTS_VOICE", self.tts_voice_combo.currentText().strip() or "zh-CN-XiaoxiaoNeural")
        set_key(str(ENV_PATH), "WINGMIND_WHISPER_MODEL", self.whisper_model_combo.currentText())
        self.load_from_env()
        self.msg_lbl.setStyleSheet("color:#22c55e;")
        self.msg_lbl.setText("已保存 ✓")
        self.settings_saved.emit()

    def _on_test_clicked(self) -> None:
        self.btn_test.setEnabled(False)
        self.msg_lbl.setStyleSheet("color:#9bb0d3;")
        self.msg_lbl.setText("正在测试 DeepSeek 连通性…")
        self.test_llm_requested.emit()

    def handle_llm_test_result(self, res: dict[str, Any]) -> None:
        self.btn_test.setEnabled(True)
        if res.get("ok"):
            self.msg_lbl.setStyleSheet("color:#22c55e;")
            self.msg_lbl.setText(
                f"连通成功 ({res.get('model')}, {res.get('latency_ms')}ms): {res.get('reply')}"
            )
        else:
            self.msg_lbl.setStyleSheet("color:#ef4444;")
            self.msg_lbl.setText(f"连接失败: {res.get('error')}")
