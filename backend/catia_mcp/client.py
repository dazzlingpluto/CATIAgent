from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from backend.config import load_settings, resolve_path


# Only client-side reads may be retried. Unknown tools always require confirmation.
READ_ONLY_TOOLS = frozenset({
    "catia_list_documents", "catia_get_active_document_info", "catia_get_parameters",
    "catia_get_inertia", "catia_get_bounding_box", "catia_measure_distance",
    "catia_list_features", "catia_list_bodies", "catia_list_faces", "catia_list_edges",
    "catia_list_relations", "catia_list_components", "catia_list_constraints",
    "catia_gsd_list_elements", "catia_sketch_get_geometry", "catia_drawing_list_view_geometry",
    "catia_kin_get_mechanism_info", "catia_diagnose",
})

TelemetryCallback = Callable[[dict[str, Any]], Awaitable[None] | None]


class CatiaMCPClient:
    """Async MCP stdio client maintaining a dedicated CATIA COM subprocess."""

    def __init__(self) -> None:
        self.settings = load_settings()
        self.logs_dir = resolve_path(self.settings["paths"]["logs_dir"])
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = self.logs_dir / "mcp_calls.jsonl"
        self._owner: asyncio.Task | None = None
        self._shutdown = asyncio.Event()
        self._session: ClientSession | None = None
        self._lock = asyncio.Lock()
        self._callbacks: list[TelemetryCallback] = []
        self._python_exe = self.settings["mcp_python"]

    def add_telemetry_callback(self, cb: TelemetryCallback) -> None:
        self._callbacks.append(cb)

    async def _emit(self, event: dict[str, Any]) -> None:
        with self.log_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
        for cb in list(self._callbacks):
            try:
                res = cb(event)
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass

    @property
    def is_started(self) -> bool:
        return self._session is not None

    async def start(self) -> None:
        async with self._lock:
            if self._session is not None:
                return
            if not Path(self._python_exe).is_file():
                raise FileNotFoundError("请在设置中选择已安装 catia-v5-mcp-server 的 Python 解释器。")
            # Isolated import prevents a local module or PYTHONPATH shadowing the external server.
            params = StdioServerParameters(
                command=self._python_exe,
                args=["-I", "-X", "utf8", "-m", "catia_mcp"],
                cwd=str(self.logs_dir.parent),
                env={"PYTHONUTF8": "1"},
            )
            # AnyIO scopes must be entered and exited by the same asyncio task.
            # Qt submits startup, tool calls and shutdown from separate tasks.
            ready = asyncio.get_running_loop().create_future()
            self._shutdown.clear()
            self._owner = asyncio.create_task(self._manage_session(params, ready))
            try:
                await asyncio.wait_for(ready, timeout=20)
            except BaseException:
                self._shutdown.set()
                self._owner.cancel()
                await asyncio.gather(self._owner, return_exceptions=True)
                self._owner = None
                raise

    async def _manage_session(self, params: StdioServerParameters, ready: asyncio.Future) -> None:
        try:
            async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                self._session = session
                if not ready.done():
                    ready.set_result(None)
                await self._shutdown.wait()
        except Exception as exc:
            if not ready.done():
                ready.set_exception(exc)
        finally:
            self._session = None

    async def stop(self) -> None:
        async with self._lock:
            if self._owner is not None:
                self._shutdown.set()
                await self._owner
                self._owner = None

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        if not name.startswith("catia_"):
            raise ValueError("只允许调用外部 CATIA 工具。")
        args = arguments or {}
        t0 = time.perf_counter()
        if self._session is None:
            await self.start()

        try:
            result = await self._call_with_session(name, args)
        except Exception as exc:
            await self.stop()
            if name in READ_ONLY_TOOLS:
                await self.start()
                result = await self._call_with_session(name, args)
            else:
                # A COM write can finish even if the response never arrives.
                result = {"ok": False, "code": "TRANSPORT_ERROR", "retryable": False,
                          "error": f"MCP 通信中断，操作结果未确认，请检查 CATIA。{exc}"}

        duration_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        ok = bool(result.get("ok", True)) if isinstance(result, dict) else True

        event = {
            "type": "mcp_call",
            "timestamp": datetime.now().strftime("%H:%M:%S"),
            "tool": name,
            "args": args,
            "duration_ms": duration_ms,
            "ok": ok,
            "summary": _summarize_result(result),
        }
        await self._emit(event)
        return result

    async def _call_with_session(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        assert self._session is not None
        res = await self._session.call_tool(name, args)
        # SDK 2.x uses snake_case attributes while 1.x uses the wire aliases.
        structured = getattr(res, "structured_content", getattr(res, "structuredContent", None))
        failed = getattr(res, "is_error", getattr(res, "isError", False))
        if isinstance(structured, dict):
            data = dict(structured)
            if failed:
                data["ok"] = False
                data.setdefault("error", data.get("message") or _extract_text(res))
                data.setdefault("retryable", False)
            return data
        if failed:
            text = _extract_text(res)
            return {"ok": False, "error": text}
        text = _extract_text(res)
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                parsed.setdefault("ok", True)
                return parsed
            return {"ok": True, "data": parsed}
        except Exception:
            return {"ok": True, "raw": text}

    async def list_tools(self) -> list[str]:
        return [t["name"] for t in await self.list_tool_definitions()]

    async def list_tool_definitions(self) -> list[dict[str, Any]]:
        if self._session is None:
            await self.start()
        assert self._session is not None
        res = await self._session.list_tools()
        return [t.model_dump(by_alias=True, exclude_none=True) for t in res.tools if t.name.startswith("catia_")]


def _extract_text(res: Any) -> str:
    parts = []
    for item in getattr(res, "content", []) or []:
        if hasattr(item, "text"):
            parts.append(item.text)
    return "\n".join(parts)


def _summarize_result(result: dict[str, Any]) -> str:
    if not isinstance(result, dict):
        return str(result)[:120]
    if result.get("error"):
        return f"ERR: {str(result['error'])[:120]}"
    return str(result.get("message") or result.get("raw") or "ok")[:120]
