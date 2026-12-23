from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from backend.agents import planner
from backend.catia_mcp.client import CatiaMCPClient, READ_ONLY_TOOLS
from backend.config import load_settings


def _describe(result: dict) -> str:
    if result.get("raw"):
        return str(result["raw"])
    data = result.get("data", {k: v for k, v in result.items() if k != "ok"})
    if isinstance(data, list) and all(isinstance(d, dict) and "name" in d for d in data):
        return "\n".join(f"{d['name']}  {d.get('value', d.get('type', ''))} {d.get('unit', '')}".rstrip()
                          for d in data) or "没有匹配项。"
    if not data:
        return result.get("message") or "操作完成。"
    if isinstance(data, dict):
        labels = {"volume_cm3": "体积 (cm³)", "area_cm2": "面积 (cm²)", "mass_g": "质量 (g)",
                  "mass_from_material_kg": "材料质量 (kg)", "center_of_gravity_mm": "重心 (mm)",
                  "volume_mm3": "体积 (mm³)", "name": "文档", "type": "类型", "path": "路径"}
        return "\n".join(f"{labels.get(k,k)}    {v if isinstance(v,str) else json.dumps(v,ensure_ascii=False)}"
                         for k, v in data.items())
    return json.dumps(data, ensure_ascii=False, indent=2)


class AgentWorker(QThread):
    """One serialized stdio session for chat and the manual tool dialog."""

    event_received = Signal(dict)
    error_occurred = Signal(str)
    toolbox_loaded = Signal(dict)
    toolbox_result = Signal(dict)
    toolbox_status = Signal(dict)
    llm_tested = Signal(dict)

    def __init__(self, force_offline=False, auto_connect=False):
        super().__init__()
        self.force_offline = force_offline
        self.auto_connect = auto_connect
        self._loop = None
        self._closing = threading.Event()
        self._stop = asyncio.Event()
        self._operations = asyncio.Lock()
        self._mcp = None
        self.tools = {}
        self.connected = False
        self.target = ""
        self.pending = None

    def run(self):
        asyncio.run(self._serve())

    async def _serve(self):
        self._mcp = CatiaMCPClient()
        self._loop = asyncio.get_running_loop()
        try:
            if not self._closing.is_set():
                if self.auto_connect:
                    self.connect_catia()
                await self._stop.wait()
        finally:
            self._loop = None
            async with self._operations:
                await self._mcp.stop()

    def shutdown(self):
        self._closing.set()
        loop = self._loop
        if loop and loop.is_running():
            loop.call_soon_threadsafe(self._stop.set)
        return self.wait(2500)

    async def _serialized(self, coro):
        async with self._operations:
            if self._closing.is_set():
                coro.close()
                return
            try:
                await coro
            except Exception as exc:
                self.error_occurred.emit(self._error(exc))

    @staticmethod
    def _error(exc):
        text = str(exc)
        if not text or "task group" in text.lower() or "connection closed" in text.lower():
            return "无法连接外部服务。请在设置中选择安装了 catia-v5-mcp-server 的 Python 解释器。"
        return text

    def _submit(self, coro):
        loop = self._loop
        if loop and not self._closing.is_set() and loop.is_running():
            asyncio.run_coroutine_threadsafe(self._serialized(coro), loop)
            return True
        coro.close()
        self.error_occurred.emit("后台暂时不可用，请稍后重试。")
        return False

    def _status(self):
        self.toolbox_status.emit({"connected": self.connected, "active_doc": self.target})

    async def _catalog(self, refresh=False):
        if refresh or not self.tools or not self._mcp.is_started:
            definitions = await self._mcp.list_tool_definitions()
            self.tools = {t["name"]: t for t in definitions if t["name"].startswith("catia_")}
            if not self.tools:
                raise ValueError("外部服务没有返回 CATIA 工具，请检查解释器设置。")
        return list(self.tools.values())

    async def _call(self, name, args):
        if name not in self.tools:
            raise ValueError(f"外部服务没有提供 {name}。")
        planner.validate_arguments(self.tools[name], args)
        result = await self._mcp.call_tool(name, args)
        if result.get("ok") is False:
            if result.get("code") == "TRANSPORT_ERROR" or name == "catia_connect":
                self.connected, self.target = False, ""
                self._status()
            raise ValueError(result.get("error") or result.get("message") or f"{name} 执行失败")
        self.connected = name != "catia_disconnect"
        if not self.connected:
            self.target = ""
        return result

    async def _active(self):
        info = await self._call("catia_get_active_document_info", {})
        data = info.get("data") or info
        name = data.get("name", "")
        path = data.get("path", "")
        self.target = path if path and path != "unsaved" else name
        if not self.target:
            raise ValueError("无法确认当前文档。请在 CATIA 中激活目标文档。")
        return self.target

    async def _refresh_target(self):
        self.target = ""
        if self.connected:
            try:
                await self._active()
            except ValueError:
                pass
        self._status()

    async def _check_target(self, expected):
        if not expected:
            raise ValueError("请先连接 CATIA，激活目标文档后刷新工具箱。")
        active = await self._active()
        if expected != active:
            self._status()
            raise ValueError("当前文档已切换，请核对目标后重新提交。")

    def connect_catia(self):
        self._submit(self._connect())

    async def _connect(self):
        try:
            await self._catalog()
            await self._call("catia_connect", {})
            await self._refresh_target()
        finally:
            self._status()

    def reset_session(self):
        self._submit(self._reset())

    async def _reset(self):
        await self._mcp.stop()
        self._mcp = CatiaMCPClient()
        self.connected, self.target, self.tools, self.pending = False, "", {}, None
        self._status()

    def load_toolbox(self):
        if not self._submit(self._load_toolbox_async()):
            self.toolbox_loaded.emit({"error": "请重试。"})

    async def _load_toolbox_async(self):
        try:
            tools = await self._catalog(refresh=True)
            await self._refresh_target()
            self.toolbox_loaded.emit({"tools": tools})
        except Exception as exc:
            self.toolbox_loaded.emit({"error": self._error(exc)})

    def run_native_tool(self, name, arguments, confirmed_doc=None):
        if not self._submit(self._run_native_tool_async(name, arguments, confirmed_doc)):
            self.toolbox_result.emit({"ok": False, "error": "请重试。"})

    async def _run_native_tool_async(self, name, arguments, confirmed_doc):
        try:
            if self.pending:
                raise ValueError("请先处理对话里的待确认操作。")
            if name not in self.tools:
                raise ValueError("工具不可用，请刷新。")
            if name not in READ_ONLY_TOOLS and name not in {"catia_connect", "catia_disconnect"}:
                if confirmed_doc is None:
                    raise ValueError("需要先确认操作。")
                if name not in planner.NEW_DOCS:
                    await self._check_target(confirmed_doc)
            result = await self._call(name, arguments)
            await self._refresh_target()
        except Exception as exc:
            result = {"ok": False, "error": self._error(exc)}
        self.toolbox_result.emit(result)

    def _emit(self, kind, **kwargs):
        self.event_received.emit({"type": kind, **kwargs})

    def send_query(self, query, context=None, attachment=""):
        self._submit(self._plan(query, context or [], attachment))

    async def _plan(self, query, context, attachment):
        if self.pending:
            raise ValueError("请先确认或取消上一个方案。")
        llm = load_settings()["llm"]
        if attachment and query == "打开选中的文档":
            raw = {"steps": []}
        elif self.force_offline or llm["demo_mode"]:
            raw = planner.offline(query, bool(attachment))
        else:
            raw = await asyncio.to_thread(planner.online, query, await self._catalog(), context, attachment, llm)
        if isinstance(raw, dict) and raw.get("answer") and not raw.get("steps"):
            self._emit("answer", text=str(raw["answer"]))
            return
        plan = planner.prepare(raw, await self._catalog(), attachment)
        steps = plan["steps"]
        if all(s["tool"] in READ_ONLY_TOOLS for s in steps):
            await self._execute(steps, "")
            return
        first = steps[0]["tool"]
        target = ""
        if first not in planner.NEW_DOCS or first == "catia_new_drawing" and len(steps) > 1:
            target = await self._active()
            self._status()
        self.pending = (steps, target)
        self._emit("approval", steps=steps, target=target or (attachment if first == "catia_open_document" else "新文档"))

    def decide(self, approved):
        self._submit(self._decide(approved))

    async def _decide(self, approved):
        if not self.pending:
            raise ValueError("方案已失效，请重新提交。")
        steps, target = self.pending
        self.pending = None
        if not approved:
            self._emit("answer", text="已取消，未执行方案。")
            return
        await self._execute(steps, target)

    async def _execute(self, steps, target):
        replies, files = [], []
        source = ""
        for index, item in enumerate(steps, 1):
            if self._closing.is_set():
                return
            name, args = item["tool"], dict(item["arguments"])
            self._emit("progress", text=f"{index} / {len(steps)}   {item['label']}")
            try:
                if target:
                    await self._check_target(target)
                if name == "catia_new_drawing" and target:
                    source = Path(target).name
                if name == "catia_drawing_add_view" and source:
                    args.setdefault("part_name", source)
                output = Path(args["file_path"]) if name in planner.OUTPUTS else None
                if output and output.exists():
                    raise ValueError("输出文件已存在，请重新生成方案。")
                result = await self._call(name, args)
                if output:
                    if not output.is_file() or not output.stat().st_size:
                        raise ValueError("没有找到有效输出文件，请在 CATIA 中核对。")
                    files.append(str(output))
                if name in planner.NEW_DOCS or name == "catia_save_document":
                    target = await self._active()
                    if name == "catia_open_document" and Path(target) != Path(args["file_path"]):
                        raise ValueError("当前文件与选择的文件不匹配。")
                if name in READ_ONLY_TOOLS:
                    replies.append(_describe(result))
            except Exception as exc:
                details = f"第 {index} 步「{item['label']}」停止。{self._error(exc)}"
                if index > 1:
                    details += "\n之前的操作可能已生效，请检查 CATIA。"
                self._emit("answer", text=details, files=files)
                self._status()
                return
        await self._refresh_target()
        if not replies or len(replies) != len(steps):
            replies.insert(0, f"已完成 {len(steps)} 步操作。" + (f"当前文档为 {Path(self.target).name}。" if self.target else ""))
        self._emit("answer", text="\n\n".join(replies), files=files)

    def test_llm(self, settings):
        self._submit(self._test_llm(settings))

    async def _test_llm(self, settings):
        def probe():
            from openai import OpenAI
            with OpenAI(api_key=settings["api_key"], base_url=settings["base_url"], timeout=20, max_retries=0) as client:
                client.chat.completions.create(model=settings["model"], messages=[{"role": "user", "content": "OK"}],
                                               max_tokens=16)
        try:
            await asyncio.to_thread(probe)
            self.llm_tested.emit({"ok": True})
        except Exception as exc:
            self.llm_tested.emit({"ok": False, "error": self._error(exc)})
