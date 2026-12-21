from __future__ import annotations

import asyncio
import threading
from typing import Any

from PySide6.QtCore import QThread, Signal

from backend.agents.graph import WingAgentRunner
from backend.catia_mcp.client import CatiaMCPClient
from backend.config import load_settings, resolve_path
from backend.engineering.rule_checker import RuleChecker
from catia_mcp.policy import READ_ONLY_TOOLS


class AgentWorker(QThread):
    """Background asyncio thread hosting CatiaMCPClient + WingAgentRunner."""

    event_received = Signal(dict)
    status_updated = Signal(dict)
    versions_loaded = Signal(list)
    llm_tested = Signal(dict)
    error_occurred = Signal(str)
    toolbox_loaded = Signal(dict)
    toolbox_result = Signal(dict)
    toolbox_status = Signal(dict)

    def __init__(self, force_offline: bool = False, auto_connect: bool = True) -> None:
        super().__init__()
        self.force_offline = force_offline
        self.auto_connect = auto_connect
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closing = threading.Event()
        self._stop = asyncio.Event()
        self._mcp: CatiaMCPClient | None = None
        self._runner: WingAgentRunner | None = None
        self._checker = RuleChecker()
        self._operations = asyncio.Lock()
        self._native_tools: set[str] = set()

    def run(self) -> None:
        asyncio.run(self._serve())

    async def _serve(self) -> None:
        self._loop = asyncio.get_running_loop()
        try:
            if not self._closing.is_set():
                await self._serialized(self._async_init())
                await self._stop.wait()
        except Exception as exc:
            self.error_occurred.emit(str(exc))
        finally:
            # Drain the active operation before closing the stdio task. Stopping
            # the loop mid-initialization can leave an orphaned MCP subprocess.
            self._loop = None
            async with self._operations:
                if self._mcp is not None:
                    await self._mcp.stop()

    async def _emit(self, evt: dict[str, Any]) -> None:
        self.event_received.emit(evt)

    async def _async_init(self) -> None:
        self._mcp = CatiaMCPClient()
        self._mcp.add_telemetry_callback(self._emit)
        self._runner = WingAgentRunner(
            mcp_client=self._mcp,
            emitter=self._emit,
            force_offline=self.force_offline,
        )
        if self._closing.is_set():
            return
        if self.auto_connect:
            try:
                await self._mcp.start()
                await self._mcp.call_tool("connect_catia", {"ensure_visible": True})
            except Exception as exc:
                self.error_occurred.emit(f"CATIA 启动/连接提示: {exc}")
        await self._refresh_status_async()

    def shutdown(self) -> bool:
        self._closing.set()
        loop = self._loop
        if loop and loop.is_running():
            loop.call_soon_threadsafe(self._stop.set)
        return self.wait(3000)

    async def _serialized(self, coro: Any) -> None:
        # A manual operation must not interleave with a design run or rollback.
        async with self._operations:
            if self._closing.is_set():
                coro.close()
            else:
                await coro

    def _submit(self, coro: Any) -> bool:
        loop = self._loop
        if not self._closing.is_set() and loop and loop.is_running():
            asyncio.run_coroutine_threadsafe(self._serialized(coro), loop)
            return True
        coro.close()
        return False

    def load_toolbox(self) -> None:
        if not self._submit(self._load_toolbox_async()):
            self.toolbox_loaded.emit({"error": "后台正在启动，请稍后刷新。"})

    def run_native_tool(self, name: str, arguments: dict, confirmed_doc: str | None = None) -> None:
        if not self._submit(self._run_native_tool_async(name, arguments, confirmed_doc)):
            self.toolbox_result.emit({"ok": False, "error": "后台尚未就绪，请重新打开工具箱。"})

    async def _toolbox_status(self) -> dict:
        try:
            status = await self._mcp.call_tool("get_status", {})
        except Exception as exc:
            status = {"connected": False, "error": str(exc)}
        self.toolbox_status.emit(status)
        return status

    async def _load_toolbox_async(self) -> None:
        self._native_tools.clear()
        try:
            tools = await self._mcp.list_tool_definitions()
            self._native_tools = {t["name"] for t in tools if t["name"].startswith("catia_")}
            await self._toolbox_status()
            self.toolbox_loaded.emit({"tools": tools})
        except Exception as exc:
            self.toolbox_loaded.emit({"error": str(exc)})

    async def _run_native_tool_async(
        self, name: str, arguments: dict, confirmed_doc: str | None,
    ) -> None:
        try:
            if name not in self._native_tools:
                raise ValueError("只能手动调用当前工具清单中的 catia_* 工具。")
            if name not in READ_ONLY_TOOLS:
                if confirmed_doc is None:
                    raise ValueError("操作未经确认，未执行。")
                status = await self._toolbox_status()
                if not status.get("connected"):
                    raise ValueError("CATIA 尚未连接，请先运行 catia_connect。")
                if (status.get("active_doc_path") or status.get("active_doc") or "") != confirmed_doc:
                    raise ValueError("当前文档已切换，操作已取消。请核对文档后重新确认。")
            result = await self._mcp.call_tool(name, arguments)
        except Exception as exc:
            result = {"ok": False, "error": str(exc)}
        else:
            if name == "catia_disconnect" and result.get("ok"):
                self.toolbox_status.emit({"connected": False})
            else:
                await self._toolbox_status()
        self.toolbox_result.emit(result)

    def refresh_status(self) -> None:
        self._submit(self._refresh_status_async())

    def connect_catia(self) -> None:
        self._submit(self._connect_catia_async())

    def send_query(self, query: str) -> None:
        self._submit(self._send_query_async(query))

    def submit_decision(self, run_id: str, action: str, feedback: str = "") -> None:
        self._submit(self._submit_decision_async(run_id, action, feedback))

    def list_versions(self, part_name: str = "") -> None:
        self._submit(self._list_versions_async(part_name))

    def rollback_version(self, part_name: str, version_id: str) -> None:
        self._submit(self._rollback_async(part_name, version_id))

    def import_part(self, source_file: str) -> None:
        self._submit(self._import_part_async(source_file))

    def test_llm(self) -> None:
        self._submit(self._test_llm_async())

    async def _refresh_status_async(self) -> None:
        assert self._mcp is not None and self._runner is not None
        settings = load_settings()
        catia_st: dict[str, Any] = {"connected": False, "caption": "", "docs_open": 0}
        try:
            catia_st = await self._mcp.call_tool("get_status", {})
        except Exception as exc:
            catia_st["error"] = str(exc)

        catalog = self._runner.load_catalog()
        parts = catalog.get("parts", {})
        total_params = sum(int(p.get("numeric_parameter_count", 0)) for p in parts.values())
        rules = self._checker.load_rules()
        versions_dir = resolve_path(settings["paths"]["versions_dir"])
        version_count = len(list(versions_dir.rglob("v*.json"))) if versions_dir.exists() else 0
        rag_stats = self._runner.rag.stats()
        kg_stats = self._runner.kg.stats()

        self.status_updated.emit(
            {
                "app_name": settings.get("app", {}).get("name", "WingMind · 翼智"),
                "catia": catia_st,
                "llm_mode": self._runner.llm.active_mode(),
                "llm_key_configured": bool((settings.get("llm", {}).get("api_key") or "").strip()),
                "deepseek_model": settings.get("llm", {}).get("model", "deepseek-flash"),
                "counts": {
                    "parts": len(parts),
                    "parameters": total_params,
                    "rules": len(rules),
                    "versions": version_count,
                    "knowledge": rag_stats.get("total_chunks", 0),
                    "kg_cases": kg_stats.get("design_cases", 0),
                    "kg_nodes": kg_stats.get("total_nodes", 0),
                },
            }
        )

    async def _connect_catia_async(self) -> None:
        assert self._mcp is not None
        try:
            await self._mcp.call_tool("connect_catia", {"ensure_visible": True})
        except Exception as exc:
            self.error_occurred.emit(str(exc))
        await self._refresh_status_async()

    async def _send_query_async(self, query: str) -> None:
        assert self._runner is not None
        try:
            await self._runner.start_run(query)
        except Exception as exc:
            self.error_occurred.emit(str(exc))
            self.event_received.emit({"type": "run_finished", "run_id": "", "state": {"error": str(exc)}})
        await self._refresh_status_async()

    async def _submit_decision_async(self, run_id: str, action: str, feedback: str) -> None:
        assert self._runner is not None
        try:
            await self._runner.resume_run(run_id, action=action, feedback=feedback)
        except Exception as exc:
            self.error_occurred.emit(str(exc))
            self.event_received.emit({"type": "run_finished", "run_id": run_id, "state": {"error": str(exc)}})
        await self._refresh_status_async()
        await self._list_versions_async("")

    async def _list_versions_async(self, part_name: str) -> None:
        assert self._mcp is not None
        try:
            res = await self._mcp.call_tool("list_versions", {"part_name": part_name})
            self.versions_loaded.emit(res.get("versions", []))
        except Exception as exc:
            self.error_occurred.emit(str(exc))

    async def _rollback_async(self, part_name: str, version_id: str) -> None:
        assert self._mcp is not None
        try:
            res = await self._mcp.call_tool(
                "rollback_version",
                {"part_name": part_name, "version_id": version_id},
            )
            self.event_received.emit({"type": "rollback_done", "result": res})
        except Exception as exc:
            self.error_occurred.emit(str(exc))
        await self._refresh_status_async()
        await self._list_versions_async("")

    async def _test_llm_async(self) -> None:
        assert self._runner is not None
        res = await asyncio.to_thread(self._runner.llm.test_connection)
        self.llm_tested.emit(res)

    async def _import_part_async(self, source_file: str) -> None:
        assert self._mcp is not None and self._runner is not None
        try:
            res = await self._mcp.call_tool("import_external_part", {"source_file": source_file})
            if res.get("ok"):
                pname = res.get("part_name", "")
                self._runner.last_active_part = pname
                if pname:
                    self._runner.kg.sync_part(
                        part_name=pname,
                        display_name=res.get("display_name", pname),
                        category="外部导入",
                        parameters=res.get("param_map") or [],
                        measure=res.get("measure") or {},
                    )
                    self._runner.rag.ensure_indexed()
                    self.event_received.emit({"type": "kg_updated", "kg_stats": self._runner.kg.stats()})
            self.event_received.emit({"type": "part_imported", "result": res})
        except Exception as exc:
            self.error_occurred.emit(str(exc))
        await self._refresh_status_async()
