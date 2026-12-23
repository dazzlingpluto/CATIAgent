from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QTextBrowser, QVBoxLayout, QWidget,
)

from backend import config
from backend.agents.planner import EXTENSIONS
from desktop.theme import button, decorate
from desktop.voice_controller import VoiceController
from desktop.widgets.cockpit_tab import Chat, label, row, restyle
from desktop.widgets.mcp_dialog import MCPDialog
from desktop.widgets.settings_tab import SettingsDialog
from desktop.worker import AgentWorker

APP_ICON = Path(__file__).with_name("assets") / "catiagent.ico"


class MainWindow(QMainWindow):
    def __init__(self, force_offline=False, auto_connect=False):
        super().__init__()
        self.setWindowTitle(config.load_settings()["app"]["name"])
        self.setWindowIcon(QIcon(str(APP_ICON)))
        self.resize(1200, 800)
        self.setMinimumSize(690, 540)
        self.force_offline = force_offline
        self.chats = config.folder("chats")
        self.chats.mkdir(parents=True, exist_ok=True)
        self.session = ""
        self.records = []
        self._narrow = False
        self._collapsed = False
        self.worker = AgentWorker(force_offline=force_offline, auto_connect=auto_connect)
        self.voice = VoiceController(self)
        self.toolbox = None
        self._build_ui()
        self._wire()
        self._refresh_history()
        self._settings_changed(False)
        self.worker.start()
        self.chat.input.setFocus()

    def _build_ui(self):
        canvas = QWidget()
        canvas.setObjectName("Canvas")
        self.setCentralWidget(canvas)
        root = QHBoxLayout(canvas)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.rail = QWidget()
        self.rail.setObjectName("Rail")
        self.rail.setFixedWidth(232)
        sidebar = QVBoxLayout(self.rail)
        sidebar.setContentsMargins(13, 16, 14, 16)
        sidebar.setSpacing(5)
        brand = row(8)
        brand.setContentsMargins(8, 0, 0, 16)
        logo = label("", "BrandIcon")
        logo.setPixmap(self.windowIcon().pixmap(QSize(29, 29), self.devicePixelRatioF()))
        brand.addWidget(logo)
        brand.addWidget(label("CATIAgent", "BrandName"), 1)
        collapse = button("panel", tip="收起侧栏", tone="sub")
        collapse.clicked.connect(self._toggle_rail)
        brand.addWidget(collapse)
        sidebar.addLayout(brand)
        self.new = button("new", "  新对话", kind="New", tip="新对话  Ctrl+N")
        self.files = button("folder", "  打开模型", kind="Nav", tip="选择模型  Ctrl+O")
        self.tools = button("tools", "  MCP 工具箱", kind="Nav")
        self.library = button("book", "  使用指南", kind="Nav")
        self.new.clicked.connect(self.new_session)
        self.files.clicked.connect(self._attach)
        self.tools.clicked.connect(self._toolbox)
        self.library.clicked.connect(self._help)
        for b in (self.new, self.files, self.tools, self.library):
            sidebar.addWidget(b)
        sidebar.addSpacing(18)
        header = label("最近对话")
        header.setContentsMargins(12, 0, 0, 5)
        sidebar.addWidget(header)
        self.no_history = label("暂无对话")
        self.no_history.setContentsMargins(12, 4, 0, 0)
        sidebar.addWidget(self.no_history)
        self.history = QListWidget()
        self.history.setObjectName("History")
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history.itemClicked.connect(self._load)
        self.history.itemActivated.connect(self._load)
        sidebar.addWidget(self.history, 1)
        self.workspace = button("export", "  输出文件", kind="Nav")
        self.workspace.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(config.folder("exports")))))
        self.settings = button("settings", "  设置", kind="Nav")
        self.settings.clicked.connect(lambda: self._settings())
        sidebar.addWidget(self.workspace)
        sidebar.addWidget(self.settings)
        root.addWidget(self.rail)

        surface = QVBoxLayout()
        surface.setSpacing(0)
        top = row(6)
        top.setContentsMargins(18, 14, 22, 2)
        self.expand = button("panel", tip="展开侧栏", tone="sub")
        self.expand.clicked.connect(self._toggle_rail)
        self.small_new = button("new", tip="新对话  Ctrl+N", tone="sub")
        self.small_new.clicked.connect(self.new_session)
        self.expand.hide()
        self.small_new.hide()
        top.addWidget(self.expand)
        top.addWidget(self.small_new)
        self.title = label("")
        top.addWidget(self.title)
        top.addStretch()
        self.connection = button("plug", " 连接 CATIA", kind="Connection", tone="sub", size=17,
                                 tip="连接本机 CATIA V5，必要时会启动 CATIA")
        self.connection.clicked.connect(self._connect)
        top.addWidget(self.connection)
        surface.addLayout(top)
        self.chat = Chat()
        center = row(0)
        center.addStretch(1)
        center.addWidget(self.chat, 100)
        center.addStretch(1)
        surface.addLayout(center, 1)
        root.addLayout(surface, 1)

    def _wire(self):
        self.chat.submitted.connect(self._send)
        self.chat.decision.connect(self.worker.decide)
        self.chat.mode_requested.connect(lambda: self._settings(1))
        self.chat.attach_requested.connect(self._attach)
        self.worker.event_received.connect(self._event)
        self.worker.toolbox_status.connect(self._status)
        self.worker.error_occurred.connect(self._error)
        self.chat.record.connect(self.voice.toggle_recording)
        self.chat.stop_speech.connect(self.voice.stop_speaking)
        self.voice.tts_speaking_changed.connect(self.chat.silence.setVisible)
        self.voice.recording_changed.connect(self._recording)
        self.voice.voice_error.connect(self._voice_error)
        self.voice.asr_busy_changed.connect(self._transcribing)
        self.voice.transcript_ready.connect(self._transcript)
        for keys, cb in (("Ctrl+N", self.new_session), ("Ctrl+O", self._attach),
                         ("Ctrl+B", self._toggle_rail), ("Ctrl+,", self._settings)):
            QShortcut(QKeySequence(keys), self, activated=cb)

    def _toggle_rail(self):
        self._collapsed = not self.rail.isHidden()
        self._show_rail(not self._collapsed)

    def _show_rail(self, show):
        self.rail.setVisible(show)
        self.expand.setVisible(not show)
        self.small_new.setVisible(not show)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 900
        if hasattr(self, "rail") and self._narrow != narrow:
            self._narrow = narrow
            self._show_rail(not (narrow or self._collapsed))

    def _settings(self, index=0):
        if self.chat.busy:
            return
        dialog = SettingsDialog(self.worker, self)
        dialog.tabs.setCurrentIndex(index)
        dialog.saved.connect(self._settings_changed)
        dialog.test_tts.connect(self.voice.test_tts)
        dialog.exec()
        dialog.deleteLater()
        self.chat.input.setFocus()

    def _settings_changed(self, reconnect):
        llm = config.load_settings()["llm"]
        self.chat.mode.setText("本地模式" if self.force_offline or llm["demo_mode"] else llm["model"])
        if reconnect:
            self.worker.reset_session()

    def _toolbox(self):
        if self.chat.busy:
            return
        if self.toolbox is None:
            self.toolbox = MCPDialog(self.worker, self)
            self.toolbox.setWindowModality(Qt.WindowModality.WindowModal)
        self.toolbox.show()
        self.toolbox.raise_()
        self.toolbox.refresh()

    def _help(self):
        dialog = QDialog(self)
        dialog.resize(620, 560)
        dialog.setWindowTitle("使用指南")
        layout = QVBoxLayout(dialog)
        guide = QTextBrowser()
        guide.setMarkdown(config.resolve_path("backend/knowledge/docs/catia.md").read_text(encoding="utf-8"))
        layout.addWidget(guide)
        dialog.exec()
        dialog.deleteLater()

    def _attach(self):
        if self.chat.busy:
            return
        types = " ".join("*"+ext for ext in sorted(EXTENSIONS))
        file, _ = QFileDialog.getOpenFileName(self, "选择模型或工程图", "",
                                             f"CATIA 和交换文件 ({types})")
        if file:
            self.chat.set_file(file)
            if self._narrow:
                self._show_rail(False)

    def _refresh_history(self):
        self.history.clear()
        for path in sorted(self.chats.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                title = data["title"]
                if not isinstance(title, str):
                    continue
            except (ValueError, KeyError, TypeError, OSError):
                continue
            item = QListWidgetItem(title)
            item.setToolTip(title)
            item.setData(Qt.ItemDataRole.UserRole, path.stem)
            self.history.addItem(item)
            if path.stem == self.session:
                self.history.setCurrentItem(item)
        self.no_history.setVisible(self.history.count() == 0)

    def _save(self):
        if not self.records:
            return
        title = " ".join(self.records[0]["content"].split())[:42]
        self._title(title)
        target = self.chats / (self.session + ".json")
        tmp = target.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps({"title": title, "messages": self.records}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(target)
            self._refresh_history()
        except OSError:
            self.chat.set_progress("本次对话未保存，请检查目录权限。")

    def _title(self, text):
        self.title.setToolTip(text)
        self.title.setText(self.title.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 246))

    def _load(self, item):
        if self.chat.busy:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if key == self.session:
            return
        try:
            data = json.loads((self.chats / (key + ".json")).read_text(encoding="utf-8"))
            messages = data["messages"]
            if not isinstance(messages, list) or not all(isinstance(m, dict) and isinstance(m.get("content"), str)
                                                        and m.get("role") in ("assistant", "user") for m in messages):
                raise ValueError("对话格式无效。")
        except (OSError, KeyError, TypeError, ValueError) as error:
            QMessageBox.warning(self, "无法读取对话", str(error))
            return
        self.session, self.records = key, messages
        self._title(data["title"])
        self.chat.reset(messages)
        if self._narrow:
            self._show_rail(False)

    def new_session(self):
        if self.chat.busy:
            return
        self.session, self.records = "", []
        self.title.clear()
        self.title.setToolTip("")
        self.history.clearSelection()
        self.voice.stop_speaking()
        self.chat.reset([])
        if self._narrow:
            self._show_rail(False)

    def _busy(self, busy):
        for w in (self.new, self.small_new, self.files, self.history, self.settings, self.tools, self.connection):
            w.setEnabled(not busy)
        self.chat.set_busy(busy)

    def _send(self, query, attachment):
        if not self.session:
            self.session = uuid4().hex
        self.voice.stop_speaking()
        context = [{"role": m["role"], "content": m["content"][:2500]} for m in self.records[-8:]]
        item = {"role": "user", "content": query, "attachment": attachment}
        self.records.append(item)
        self.chat.append(item)
        self._busy(True)
        self.chat.set_progress("正在准备…")
        self._save()
        self.worker.send_query(query, context, attachment)

    def _event(self, event):
        kind = event["type"]
        if kind == "progress":
            self.chat.set_progress(event["text"])
        elif kind == "approval":
            self.chat.ask(event["steps"], event["target"])
        elif kind == "answer":
            item = {"role": "assistant", "content": event["text"], "files": event.get("files", [])}
            self.records.append(item)
            self.chat.append(item)
            self._busy(False)
            self._save()
            self.voice.speak_run_result({"answer": event["text"]})

    def _error(self, text):
        self.connection.setEnabled(True)
        if self.chat.busy:
            self._event({"type": "answer", "text": text})
        else:
            self.chat.set_progress(text)

    def _connect(self):
        self.connection.setEnabled(False)
        self.connection.setText(" 连接中…")
        self.chat.set_progress()
        self.worker.connect_catia()

    def _status(self, status):
        linked = status.get("connected")
        self.connection.setEnabled(not self.chat.busy)
        name = Path(status.get("active_doc") or "").name
        self.connection.setText(" " + ((name[:30] or "已连接 CATIA") if linked else "连接 CATIA"))
        self.connection.setToolTip((status.get("active_doc") or "刷新当前文档") if linked else "连接本机 CATIA V5")
        restyle(self.connection, "connected", bool(linked))
        decorate(self.connection, "check" if linked else "plug", "ok" if linked else "sub", 17)

    def _recording(self, on, seconds, level):
        if self.chat.mic.isChecked() != on:
            self.chat.mic.setChecked(on)
        decorate(self.chat.mic, "stop" if on else "mic", "danger" if on else "sub", 20)
        self.chat.set_progress(f"录音中  {int(seconds)} 秒，点击方块结束" if on else "")

    def _transcribing(self, on, text):
        self.chat.mic.setEnabled(not on)
        self.chat.set_progress("正在转写…" if on else "")

    def _voice_error(self, text):
        self.chat.mic.setChecked(False)
        self.chat.set_progress(text)

    def _transcript(self, text, auto):
        self.chat.input.insertPlainText(text)
        if auto and not self.chat.busy:
            self.chat.submit()

    def closeEvent(self, event):
        voice_stopped = self.voice.shutdown()
        if not self.worker.shutdown() or not voice_stopped:
            event.ignore()
            self.setEnabled(False)
            self.setWindowTitle("CATIAgent · 正在结束任务")
            QTimer.singleShot(400, self.close)
            return
        event.accept()
