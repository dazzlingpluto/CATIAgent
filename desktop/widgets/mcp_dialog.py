"""Manual access to the native CATIA tools on the desktop's existing MCP session."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from jsonschema import SchemaError, ValidationError, validate
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from catia_mcp.policy import READ_ONLY_TOOLS

if TYPE_CHECKING:
    from desktop.worker import AgentWorker


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def _label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _kind(name: str) -> str:
    if not name.startswith("catia_"):
        return "翼智工作流"
    return "只读" if name in READ_ONLY_TOOLS else "需确认"


def _param_summary(schema: dict) -> str:
    required = schema.get("required", [])
    fields = schema.get("properties", {})
    lines = []
    for key in sorted(fields, key=lambda k: k not in required):
        spec = fields[key]
        details = ["必填" if key in required else "可选", str(spec.get("type", "JSON"))]
        if "default" in spec:
            details.append("默认 " + json.dumps(spec["default"], ensure_ascii=False))
        if "enum" in spec:
            details.append("取值 " + " / ".join(map(str, spec["enum"])))
        lines.append(f"{key}    {' · '.join(details)}")
        if spec.get("description"):
            lines.append("    " + spec["description"])
    return "\n".join(lines) or "无需提供参数。"


class MCPDialog(QDialog):
    def __init__(self, worker: AgentWorker, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.worker = worker
        self.definitions: dict[str, dict] = {}
        self.active_doc = ""
        self.busy = False
        self.setWindowTitle("MCP 工具箱 · 翼智")
        self.resize(1050, 740)
        self.setMinimumSize(780, 550)
        self.setStyleSheet("""
            QListWidget::item { padding: 6px 8px; }
            QPlainTextEdit { font-family: Consolas, 'Microsoft YaHei UI'; }
            QLabel#ToolName { font-size: 17px; font-weight: bold; color: #7dd3fc; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        top = QHBoxLayout()
        self.context = _label("正在读取 CATIA 状态…")
        self.refresh_btn = QPushButton("刷新工具与文档")
        self.refresh_btn.clicked.connect(self.refresh)
        top.addWidget(self.context, 1)
        top.addWidget(self.refresh_btn)
        layout.addLayout(top)

        split = QSplitter()
        left, right = QWidget(), QWidget()
        split.addWidget(left)
        split.addWidget(right)
        split.setChildrenCollapsible(False)
        split.setSizes([310, 690])
        layout.addWidget(split, 1)
        nav, panel = QVBoxLayout(left), QVBoxLayout(right)
        nav.setContentsMargins(0, 0, 8, 0)
        panel.setContentsMargins(8, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索工具名、说明或参数")
        self.search.setClearButtonEnabled(True)
        self.category = QComboBox()
        self.category.addItems(["全部工具", "只读", "需确认", "翼智工作流"])
        self.count = _label()
        filters = QHBoxLayout()
        filters.addWidget(self.category)
        filters.addWidget(self.count, 1)
        self.tools = QListWidget()
        nav.addWidget(self.search)
        nav.addLayout(filters)
        nav.addWidget(self.tools, 1)

        self.name = _label()
        self.name.setObjectName("ToolName")
        self.description = _label()
        self.schema = QPlainTextEdit(readOnly=True)
        self.args = QPlainTextEdit()
        self.result = QPlainTextEdit(readOnly=True)
        self.result.setPlaceholderText("执行后在此显示返回值和错误信息。")
        self.status = _label()
        self.execute_btn = QPushButton("执行工具")
        self.execute_btn.setObjectName("PrimaryBtn")
        self.execute_btn.clicked.connect(self._execute)
        self.copy_btn = QPushButton("复制结果")
        self.copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self.result.toPlainText()))
        panel.addWidget(self.name)
        panel.addWidget(self.description)
        params = QHBoxLayout()
        params.addWidget(_label("参数说明"), 1)
        self.raw_schema = QCheckBox("显示 JSON Schema")
        self.raw_schema.toggled.connect(self._show_schema)
        params.addWidget(self.raw_schema)
        panel.addLayout(params)
        panel.addWidget(self.schema, 3)
        panel.addWidget(_label("调用参数 · JSON 对象"))
        panel.addWidget(self.args, 2)
        actions = QHBoxLayout()
        actions.addWidget(self.status, 1)
        actions.addWidget(self.execute_btn)
        panel.addLayout(actions)
        output = QHBoxLayout()
        output.addWidget(_label("执行结果"), 1)
        output.addWidget(self.copy_btn)
        panel.addLayout(output)
        panel.addWidget(self.result, 3)
        warning = _label("原生工具直接操作 CATIA 当前文档。翼智不会自动创建版本，无法从版本历史撤销这些操作。")
        warning.setStyleSheet("color: #fcd34d;")
        layout.addWidget(warning)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.search.textChanged.connect(self._filter)
        self.category.currentIndexChanged.connect(self._filter)
        self.tools.currentTextChanged.connect(self._select)
        self.worker.toolbox_loaded.connect(self._loaded)
        self.worker.toolbox_status.connect(self._show_context)
        self.worker.toolbox_result.connect(self._finished)
        self._set_busy(False)

    def _show_context(self, status: dict) -> None:
        self.active_doc = status.get("active_doc_path") or status.get("active_doc") or ""
        if status.get("connected"):
            self.context.setText(f"● CATIA 已连接    当前文档  {self.active_doc or '无'}")
        else:
            self.context.setText("○ CATIA 未连接    可选择 catia_connect 连接")
        self.context.setToolTip(status.get("error", ""))

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for w in (self.tools, self.search, self.category, self.refresh_btn):
            w.setEnabled(not busy)
        native = self._selected().startswith("catia_")
        self.args.setReadOnly(busy or not native)
        self.execute_btn.setEnabled(not busy and native)
        self.copy_btn.setEnabled(bool(self.result.toPlainText()))

    def _selected(self) -> str:
        item = self.tools.currentItem()
        return item.text() if item else ""

    def refresh(self) -> None:
        if self.busy:
            return
        self._set_busy(True)
        self.status.setText("正在读取工具清单…")
        self.worker.load_toolbox()

    def _loaded(self, payload: dict) -> None:
        previous = self.definitions.get(self._selected())
        self.definitions = {t["name"]: t for t in payload.get("tools", [])}
        self.status.clear()
        self._filter(reset=previous != self.definitions.get(self._selected()))
        if payload.get("error"):
            self.status.setText("读取失败，请重试。")
            self.result.setPlainText(_json(payload))
        self._set_busy(False)

    def _filter(self, *, reset: bool = False) -> None:
        current = self._selected()
        query = self.search.text().strip().casefold()
        names = []
        for name, definition in self.definitions.items():
            if self.category.currentIndex() and _kind(name) != self.category.currentText():
                continue
            properties = definition.get("inputSchema", {}).get("properties", {})
            if query in " ".join([name, definition.get("description") or "", *properties]).casefold():
                names.append(name)
        names.sort(key=lambda n: (not n.startswith("catia_"), n))
        self.count.setText(f"{len(names)} / {len(self.definitions)} 个工具")
        self.tools.blockSignals(True)
        self.tools.clear()
        self.tools.addItems(names)
        self.tools.setCurrentRow(names.index(current) if current in names else (0 if names else -1))
        self.tools.blockSignals(False)
        if reset or not current or self._selected() != current:
            self._select(self._selected())

    def _show_schema(self) -> None:
        tool = self.definitions.get(self._selected())
        if not tool:
            self.schema.clear()
            return
        schema = tool.get("inputSchema", {})
        self.schema.setPlainText(_json(schema) if self.raw_schema.isChecked() else _param_summary(schema))

    def _select(self, name: str) -> None:
        tool = self.definitions.get(name, {})
        schema = tool.get("inputSchema", {})
        self.name.setText(f"{name}    ·    {_kind(name)}" if name else "没有匹配的工具")
        self.description.setText(tool.get("description") or "")
        self._show_schema()
        required = {k: schema.get("properties", {}).get(k, {}).get("default") for k in schema.get("required", [])}
        self.args.setPlainText(_json(required) if tool else "")
        self.result.clear()
        self.status.setText("")
        self.execute_btn.setText("确认并执行…" if _kind(name) == "需确认" else "执行工具")
        if tool and _kind(name) == "翼智工作流":
            self.status.setText("请从翼智原有页面发起此操作。")
        elif required:
            self.status.setText("请填写必填参数，替换 null。")
        self._set_busy(self.busy)

    def _confirm(self, name: str, arguments: dict) -> bool:
        box = QDialog(self)
        box.setWindowTitle("确认 CATIA 操作")
        box.resize(530, 360)
        layout = QVBoxLayout(box)
        layout.addWidget(_label(f"执行工具  {name}\n当前文档  {self.active_doc or '无'}"))
        warning = "此操作可能修改模型或文件。翼智不提供版本回滚。"
        if name == "catia_close_document" and not arguments.get("save"):
            warning = "此操作将关闭文档，未保存的修改可能丢失。翼智不提供版本回滚。"
        note = _label(warning)
        note.setStyleSheet("color: #fcd34d;")
        layout.addWidget(note)
        params = QPlainTextEdit(readOnly=True)
        params.setPlainText(_json(arguments))
        layout.addWidget(params)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel, approve = QPushButton("取消"), QPushButton("确认执行")
        cancel.setDefault(True)
        approve.setAutoDefault(False)
        approve.setObjectName("AmberBtn")
        cancel.clicked.connect(box.reject)
        approve.clicked.connect(box.accept)
        actions.addWidget(cancel)
        actions.addWidget(approve)
        layout.addLayout(actions)
        approved = box.exec() == QDialog.DialogCode.Accepted
        box.deleteLater()
        return approved

    def _execute(self) -> None:
        name = self._selected()
        if self.busy or not name.startswith("catia_") or name not in self.definitions:
            return
        try:
            args = json.loads(self.args.toPlainText())
            if not isinstance(args, dict):
                raise ValueError("参数须为 JSON 对象。")
            _json(args)  # Reject non-finite numbers accepted by json.loads.
            schema = self.definitions[name]["inputSchema"]
            unknown = args.keys() - schema.get("properties", {}).keys()
            if unknown:
                raise ValueError("未知参数 " + ", ".join(sorted(unknown)))
            validate(args, schema)
        except (ValueError, ValidationError, SchemaError) as exc:
            self._finished({"ok": False, "error": str(exc)})
            self.status.setText("参数有误，未执行。")
            return
        target = None
        if name not in READ_ONLY_TOOLS:
            target = self.active_doc
            if not self._confirm(name, args):
                self.status.setText("已取消，未执行。")
                return
        self.status.setText("正在执行…")
        self.result.clear()
        self._set_busy(True)
        self.worker.run_native_tool(name, args, target)

    def _finished(self, result: dict) -> None:
        self.result.setPlainText(_json(result))
        self.status.setText("执行完成" if result.get("ok") else "执行失败，请查看结果。")
        self._set_busy(False)
