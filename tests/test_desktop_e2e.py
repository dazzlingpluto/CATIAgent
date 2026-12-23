"""Exercise the real PySide shell with a disposable workspace. No CATIA writes."""
import json
import os
import shutil
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QTabWidget, QPushButton

from backend import config
from desktop.main_window import MainWindow
from desktop.theme import apply_theme, init_theme, palette, LIGHT, DARK
from desktop.widgets.cockpit_tab import Message
from desktop.widgets.settings_tab import SettingsDialog


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    instance = QApplication.instance() or QApplication([])
    init_theme(instance, "system")
    return instance


def until(app, condition):
    deadline = time.monotonic() + 4
    while not condition() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    app.processEvents()
    assert condition()


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    shutil.copyfile(config.PROJECT_ROOT/"config/settings.yaml", tmp_path/"config/settings.yaml")
    shutil.copytree(config.PROJECT_ROOT/"backend/knowledge/docs", tmp_path/"backend/knowledge/docs")
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(config, "ENV_PATH", tmp_path/".env")
    monkeypatch.setenv("CATIAGENT_VOICE_TTS_ENABLED", "false")
    monkeypatch.setenv("CATIAGENT_THEME", "system")
    config.ensure_workspace()
    apply_theme("system")
    w = MainWindow(force_offline=True)
    w.show()
    until(app, lambda: w.worker._loop is not None)
    yield w
    w.close()
    assert not w.worker.isRunning()
    w.deleteLater()
    app.processEvents()


def test_minimal_home(window, app):
    w = window
    assert w.windowTitle() == "CATIAgent"
    assert w.findChild(QLabel, "BrandName").text() == "CATIAgent"
    assert not w.findChild(QLabel, "BrandIcon").pixmap().isNull()
    assert {16, 32, 48, 256} <= {s.width() for s in w.windowIcon().availableSizes()}
    assert not w.findChildren(QTabWidget)
    assert not w.worker._mcp.is_started and w.chat.intro.isVisible()
    assert not w.chat.send.isEnabled()
    w.resize(760, 580)
    app.processEvents()
    assert w.rail.isHidden() and w.expand.isVisible()
    w.expand.click()
    assert w.rail.isVisible()
    assert w.chat.composer.width() < w.width()
    w.chat.findChildren(QPushButton, "Chip")[0].click()
    assert "圆柱" in w.chat.input.toPlainText()
    assert w.chat.send.isEnabled()


def test_settings_preview_cancel_save_and_follow(window, app):
    previous = palette()
    dialog = SettingsDialog(window.worker, window)
    assert dialog.theme.currentData() == "system"
    dialog.theme.setCurrentIndex(2)
    assert palette() is DARK
    dialog.theme.setCurrentIndex(1)
    assert palette() is LIGHT
    dialog.reject()
    assert palette() is previous
    assert not config.ENV_PATH.exists()
    dialog = SettingsDialog(window.worker, window)
    dialog.theme.setCurrentIndex(2)
    dialog.mode.setCurrentIndex(0)
    dialog._save()
    assert config.load_settings()["app"]["theme"] == "dark"
    assert "DEEPSEEK_API_KEY" not in config.ENV_PATH.read_text(encoding="utf-8")
    assert palette() is DARK
    apply_theme("system")
    assert palette() is previous


def test_chat_shortcuts_and_history(window, app):
    box = window.chat
    box.fill("如何生成三视图？")
    box.input.moveCursor(box.input.textCursor().MoveOperation.End)
    QTest.keyClick(box.input, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert "\n" in box.input.toPlainText()
    QTest.keyClick(box.input, Qt.Key.Key_Return)
    until(app, lambda: len(window.records) == 2)
    assert "主视图" in window.records[1]["content"]
    assert not window.worker._mcp.is_started
    assert not box.intro.isVisible() and window.history.count() == 1
    path = next(window.chats.glob("*.json"))
    assert len(json.loads(path.read_text(encoding="utf-8"))["messages"]) == 2
    window.new.click()
    assert not window.records and box.intro.isVisible()
    window.history.itemClicked.emit(window.history.item(0))
    assert len(window.records) == 2
    app.processEvents()
    for message in box.thread.findChildren(Message):
        assert message.document().size().height() <= message.height()


def test_single_review_and_revise(window, app, monkeypatch):
    from unittest.mock import AsyncMock
    client = window.worker._mcp
    names = ["new_part", "create_sketch", "sketch_circle", "close_sketch", "pad", "fit_all"]
    tools = [{"name": "catia_"+name, "inputSchema": {"type": "object"}} for name in names]
    monkeypatch.setattr(client, "list_tool_definitions", AsyncMock(return_value=tools))
    monkeypatch.setattr(client, "call_tool", AsyncMock())
    query = "创建一个直径 50 mm、高 20 mm 的圆柱"
    window.chat.fill(query)
    window.chat.submit()
    until(app, lambda: window.chat.reviewing)
    assert "半径 25" in window.chat.details.toPlainText()
    assert not window.new.isEnabled()
    window.chat.show_tools.click()
    assert "catia_pad" in window.chat.details.toPlainText()
    window.chat.revise.click()
    until(app, lambda: not window.chat.busy)
    assert window.chat.input.toPlainText() == query
    assert window.new.isEnabled() and window.worker.pending is None
    client.call_tool.assert_not_called()


def test_toolbox_reuses_session(window, app, monkeypatch):
    from unittest.mock import AsyncMock
    client = window.worker._mcp
    tools = [{"name": "catia_list_documents", "inputSchema": {"type": "object"}}]
    monkeypatch.setattr(client, "list_tool_definitions", AsyncMock(return_value=tools))
    monkeypatch.setattr(client, "call_tool", AsyncMock())
    window.tools.click()
    first = window.toolbox
    until(app, lambda: not first.busy)
    assert first.tools.count() == 1
    first.close()
    window.tools.click()
    until(app, lambda: not first.busy)
    assert first is window.toolbox
    first.close()
    client.call_tool.assert_not_called()
