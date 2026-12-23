from pathlib import Path

from dotenv import set_key
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from backend import config
from desktop.theme import apply_theme
from desktop.widgets.cockpit_tab import label


class SettingsDialog(QDialog):
    saved = Signal(bool)
    test_tts = Signal()

    def __init__(self, worker, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setMinimumWidth(555)
        self.settings = settings = config.load_settings()
        self.initial_theme = settings["app"]["theme"]
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        box.setSpacing(18)
        self.tabs = QTabWidget()
        box.addWidget(self.tabs)

        def page(title):
            widget = QWidget()
            form = QFormLayout(widget)
            form.setContentsMargins(4, 18, 4, 10)
            form.setVerticalSpacing(14)
            form.setHorizontalSpacing(18)
            self.tabs.addTab(widget, title)
            return form

        def note(form, text):
            tip = label(text)
            tip.setWordWrap(True)
            form.addRow(tip)

        general = page("通用")
        self.theme = QComboBox()
        for title, name in [("跟随系统", "system"), ("浅色", "light"), ("深色", "dark")]:
            self.theme.addItem(title, name)
        self.theme.setCurrentIndex(max(0, self.theme.findData(self.initial_theme)))
        self.theme.currentIndexChanged.connect(lambda: apply_theme(self.theme.currentData()))
        general.addRow("外观", self.theme)
        self.python = QLineEdit(settings["mcp_python"])
        select = QPushButton("选择…")
        select.clicked.connect(self._browse)
        exe = QHBoxLayout()
        exe.addWidget(self.python, 1)
        exe.addWidget(select)
        general.addRow("MCP Python", exe)
        note(general, "选择已安装 catia-v5-mcp-server 的 python.exe。更换后会断开当前工具会话，CATIA 文档将保持打开。")
        note(general, "Enter 发送   ·   Shift+Enter 换行   ·   Ctrl+N 新对话   ·   Ctrl+O 选择文件")
        model = page("对话")
        llm = settings["llm"]
        self.mode = QComboBox()
        self.mode.addItems(["本地模式", "在线模式"])
        self.mode.setCurrentIndex(int(not llm["demo_mode"]))
        self.model = QLineEdit(llm["model"])
        self.url = QLineEdit(llm["base_url"])
        self.key = QLineEdit(llm["api_key"])
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        model.addRow("运行模式", self.mode)
        model.addRow("模型", self.model)
        model.addRow("服务地址", self.url)
        model.addRow("API Key", self.key)
        note(model, "本地模式支持常用指令。在线模式会向所选服务发送需求、最近对话、附件名和工具说明，可能产生费用。")
        self.probe = QPushButton("测试连接")
        self.probe.clicked.connect(lambda: self._test(worker))
        worker.llm_tested.connect(self._tested)
        model.addRow("", self.probe)
        speech = page("语音")
        voice = settings["voice"]
        self.speak = QCheckBox("自动播报回答")
        self.speak.setChecked(voice["tts_enabled"])
        self.auto = QCheckBox("语音转写后直接发送")
        self.auto.setChecked(voice["auto_send"])
        self.engine = QComboBox()
        self.engine.addItems(["sapi", "edge-tts"])
        self.engine.setCurrentText(voice["tts_engine"])
        self.voice = QLineEdit(voice["tts_voice"])
        self.whisper = QLineEdit(voice["whisper_model"])
        speech.addRow(self.speak)
        speech.addRow(self.auto)
        speech.addRow("语音引擎", self.engine)
        speech.addRow("在线音色", self.voice)
        speech.addRow("Whisper 模型", self.whisper)
        note(speech, "SAPI 使用 Windows 本地语音。Edge TTS 需要联网。首次录音可能需要下载识别模型。")
        test = QPushButton("试听已保存的音色")
        test.clicked.connect(self.test_tts)
        speech.addRow("", test)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存")
        save.setObjectName("PrimaryBtn")
        save.clicked.connect(self._save)
        actions.addWidget(cancel)
        actions.addWidget(save)
        box.addLayout(actions)
        self.initial_values = self._values()

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 MCP 解释器", self.python.text(), "Python (python.exe)")
        if path:
            self.python.setText(path)

    def _test(self, worker):
        self.probe.setEnabled(False)
        self.probe.setText("测试中…")
        worker.test_llm({"base_url": self.url.text().strip(), "model": self.model.text().strip(),
                         "api_key": self.key.text().strip()})

    def _tested(self, result):
        self.probe.setEnabled(True)
        self.probe.setText("连接正常" if result["ok"] else "重新测试")
        if not result["ok"]:
            QMessageBox.warning(self, "连接失败", result["error"])

    def reject(self):
        apply_theme(self.initial_theme)
        super().reject()

    def _values(self):
        return {
            "CATIAGENT_THEME": self.theme.currentData(),
            "CATIAGENT_DEMO_MODE": not self.mode.currentIndex(),
            "DEEPSEEK_MODEL": self.model.text().strip(),
            "DEEPSEEK_BASE_URL": self.url.text().strip(),
            "DEEPSEEK_API_KEY": self.key.text().strip(),
            "CATIAGENT_VOICE_TTS_ENABLED": self.speak.isChecked(),
            "CATIAGENT_VOICE_AUTO_SEND": self.auto.isChecked(),
            "CATIAGENT_VOICE_TTS_ENGINE": self.engine.currentText(),
            "CATIAGENT_VOICE_TTS_VOICE": self.voice.text().strip(),
            "CATIAGENT_WHISPER_MODEL": self.whisper.text().strip(),
        }

    def _save(self):
        python = self.python.text().strip().strip('"')
        changed = python != self.settings["mcp_python"]
        if changed and (not Path(python).is_file() or Path(python).name.lower() != "python.exe"):
            QMessageBox.warning(self, "设置", "请指定有效的 python.exe。")
            return
        # Changing appearance must not persist credentials inherited from the environment.
        values = {k: v for k, v in self._values().items() if self.initial_values[k] != v}
        if (self.mode.currentIndex() and not self.key.text().strip()
                and ({"CATIAGENT_DEMO_MODE", "DEEPSEEK_API_KEY"} & values.keys())):
            QMessageBox.warning(self, "设置", "在线模式需要 API Key。")
            return
        if changed:
            values["CATIAGENT_MCP_PYTHON"] = Path(python).as_posix()
        try:
            for k, v in values.items():
                set_key(str(config.ENV_PATH), k, str(v).lower() if isinstance(v, bool) else str(v))
        except OSError as exc:
            QMessageBox.warning(self, "未能保存", str(exc))
            return
        self.saved.emit(changed)
        self.accept()
