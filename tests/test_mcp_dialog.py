"""Offline Qt tests for manual MCP dispatch. No subprocess, CATIA or provider."""
import asyncio
import json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QObject, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPlainTextEdit, QPushButton  # noqa: E402

from desktop.theme import DARK_AVIATION_QSS  # noqa: E402
from desktop.widgets.mcp_dialog import MCPDialog  # noqa: E402


TOOLS = [
    {"name": "catia_list_documents", "description": "List the open documents.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "catia_pad", "description": "Create a Pad from a sketch.",
     "inputSchema": {"type": "object", "required": ["height"], "properties": {
         "height": {"type": "number", "description": "Extrusion height in millimetres"},
         "direction": {"type": "string", "enum": ["normal", "reverse", "both"]},
     }}},
    {"name": "catia_close_document", "description": "Close the current document.",
     "inputSchema": {"type": "object", "properties": {"save": {"type": "boolean", "default": False}}}},
    {"name": "catia_disconnect", "description": "Disconnect.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "create_solid_part", "description": "WingMind design workflow.",
     "inputSchema": {"type": "object", "properties": {}}},
]
STATUS = {"connected": True, "active_doc": "Wheel.CATPart"}


class FakeWorker(QObject):
    toolbox_loaded = Signal(dict)
    toolbox_result = Signal(dict)
    toolbox_status = Signal(dict)

    def __init__(self):
        super().__init__()
        self.run_native_tool = Mock()

    def load_toolbox(self):
        self.toolbox_status.emit(STATUS)
        self.toolbox_loaded.emit({"tools": TOOLS})


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    instance.setStyleSheet(DARK_AVIATION_QSS)
    return instance


@pytest.fixture
def dialog(app):
    box = MCPDialog(FakeWorker())
    box.open()
    box.refresh()
    app.processEvents()
    yield box
    box.close()
    box.deleteLater()
    app.processEvents()


def test_read_only_and_high_level_routes(dialog):
    assert dialog.tools.count() == 5 and "Wheel.CATPart" in dialog.context.text()
    dialog.category.setCurrentText("翼智工作流")
    assert dialog.tools.count() == 1
    assert not dialog.execute_btn.isEnabled()
    dialog._execute()
    dialog.worker.run_native_tool.assert_not_called()
    dialog.category.setCurrentText("只读")
    dialog.search.setText("documents")
    assert dialog.tools.count() == 1
    dialog.execute_btn.click()
    dialog.worker.run_native_tool.assert_called_once_with("catia_list_documents", {}, None)
    assert not dialog.execute_btn.isEnabled()
    dialog._execute()
    assert dialog.worker.run_native_tool.call_count == 1
    payload = {"ok": True, "data": [{"name": "Wheel.CATPart"}]}
    dialog.worker.toolbox_result.emit(payload)
    assert json.loads(dialog.result.toPlainText()) == payload
    assert dialog.execute_btn.isEnabled()


def test_toolbox_reopens_in_same_main_window_session(app, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget
    from desktop import main_window

    worker = FakeWorker()
    worker.start, worker.shutdown = Mock(), Mock()
    monkeypatch.setattr(main_window, "AgentWorker", lambda **kwargs: worker)
    monkeypatch.setattr(main_window, "VoiceController", lambda parent: Mock())
    for tab in ("CockpitTab", "ModelsTab", "KnowledgeTab", "VersionsTab", "SettingsTab"):
        monkeypatch.setattr(main_window, tab, QWidget)
    monkeypatch.setattr(main_window.MainWindow, "_wire_signals", lambda self: None)
    win = main_window.MainWindow(force_offline=True, auto_connect=False)
    assert win.tabs.count() == 5
    assert win.tabs.cornerWidget(Qt.Corner.TopRightCorner) is win.btn_mcp
    win.btn_mcp.click()
    first = win._toolbox
    assert first.worker is worker and first.tools.count() == len(TOOLS)
    first.close()
    win.btn_mcp.click()
    assert win._toolbox is first and first.isVisible()
    first.close()
    win.close()
    worker.start.assert_called_once()
    worker.shutdown.assert_called_once()
    win.deleteLater()
    app.processEvents()


def test_filters_json_validation_and_confirmation(dialog, monkeypatch):
    dialog.search.setText("height")
    assert dialog.tools.count() == 1 and "Extrusion height" in dialog.schema.toPlainText()
    assert "必填" in dialog.schema.toPlainText()
    dialog.raw_schema.click()
    assert json.loads(dialog.schema.toPlainText()) == TOOLS[1]["inputSchema"]
    assert json.loads(dialog.args.toPlainText()) == {"height": None}
    confirm = Mock(return_value=False)
    monkeypatch.setattr(dialog, "_confirm", confirm)
    for text in ("{", "[]", "{}", '{"height":"ten"}', '{"height":5,"extr":1}', '{"height":NaN}'):
        dialog.args.setPlainText(text)
        dialog.execute_btn.click()
        assert "未执行" in dialog.status.text()
    confirm.assert_not_called()
    dialog.args.setPlainText('{"height":5}')
    dialog.search.clear()
    dialog.refresh()
    assert json.loads(dialog.args.toPlainText()) == {"height": 5}
    dialog.execute_btn.click()
    confirm.assert_called_once_with("catia_pad", {"height": 5})
    dialog.worker.run_native_tool.assert_not_called()
    confirm.return_value = True
    dialog.execute_btn.click()
    dialog.worker.run_native_tool.assert_called_once_with("catia_pad", {"height": 5}, "Wheel.CATPart")
    dialog.worker.toolbox_result.emit({"ok": False, "message": "CAD error"})
    assert "CAD error" in dialog.result.toPlainText() and "失败" in dialog.status.text()


def test_close_document_confirmation_defaults_to_cancel(dialog):
    dialog.search.setText("catia_close_document")
    dialog.args.setPlainText('{"save":false}')
    observed = {}

    def inspect_confirmation():
        box = QApplication.activeModalWidget()
        if isinstance(box, QDialog) and box is not dialog:
            observed["labels"] = "\n".join(w.text() for w in box.findChildren(QLabel))
            observed["args"] = box.findChild(QPlainTextEdit).toPlainText()
            observed["default"] = next((b.text() for b in box.findChildren(QPushButton) if b.isDefault()), "")
            box.reject()

    QTimer.singleShot(0, inspect_confirmation)
    dialog.execute_btn.click()
    assert "Wheel.CATPart" in observed["labels"] and "可能丢失" in observed["labels"]
    assert json.loads(observed["args"]) == {"save": False} and observed["default"] == "取消"
    dialog.worker.run_native_tool.assert_not_called()


def test_worker_uses_session_and_checks_current_target(app):
    from desktop.worker import AgentWorker

    async def run():
        worker = AgentWorker(force_offline=True, auto_connect=False)
        client = Mock()
        worker._mcp = client
        client.list_tool_definitions = AsyncMock(return_value=TOOLS)
        client.call_tool = AsyncMock(side_effect=lambda name, args: STATUS if name == "get_status" else {"ok": True})
        results, states = [], []
        worker.toolbox_result.connect(results.append)
        worker.toolbox_status.connect(states.append)
        await worker._load_toolbox_async()
        client.list_tool_definitions.assert_awaited_once()
        client.call_tool.reset_mock()
        for name in ("catia_unregistered", "create_solid_part", "catia_pad"):
            await worker._run_native_tool_async(name, {}, None)
            assert results[-1]["ok"] is False
        client.call_tool.assert_not_awaited()
        await worker._run_native_tool_async("catia_pad", {"height": 4}, "Other.CATPart")
        assert "已切换" in results[-1]["error"]
        client.call_tool.assert_awaited_once_with("get_status", {})
        await worker._run_native_tool_async("catia_pad", {"height": 4}, "Wheel.CATPart")
        client.call_tool.assert_any_await("catia_pad", {"height": 4})
        assert results[-1]["ok"]
        client.call_tool.reset_mock()
        await worker._run_native_tool_async("catia_disconnect", {}, None)
        client.call_tool.assert_awaited_once_with("catia_disconnect", {})
        assert not states[-1]["connected"]

        order = []

        async def task(n):
            order.append(n)
            await asyncio.sleep(0)
            order.append(n)

        await asyncio.gather(*(worker._serialized(task(n)) for n in range(3)))
        assert order == [0, 0, 1, 1, 2, 2]

    asyncio.run(run())
