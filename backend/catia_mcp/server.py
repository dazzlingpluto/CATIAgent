"""WingMind's local stdio service, extending the bundled CATIA V5 MCP server."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Any

# Also support clients starting this file by absolute path from an arbitrary cwd.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mcp.types import CallToolResult
from catia_mcp import __version__ as base_version
from catia_mcp.server import CATIAMCPServer, READ_ONLY_TOOLS, failure
from backend.config import PROJECT_ROOT, ensure_workspace
from backend.catia_mcp.catia_core import CatiaManager, CatiaWorkspaceError
from backend.catia_mcp.registry import WingMindTools
from backend.catia_mcp.tools.build_assembly import register_build_assembly_tools
from backend.catia_mcp.tools.build_gsd import register_build_gsd_tools
from backend.catia_mcp.tools.build_solid import register_build_solid_tools
from backend.catia_mcp.tools.measure import register_measure_tools
from backend.catia_mcp.tools.modify import register_modify_tools
from backend.catia_mcp.tools.query import register_query_tools
from backend.catia_mcp.tools.session import register_session_tools

_NEW_DOC = {"catia_new_part", "catia_new_product", "catia_new_drawing"}
_VIEW = {"catia_fit_all", "catia_set_view", "catia_export", "catia_screenshot"}
_LOCAL = {"get_status", "list_parts", "list_versions", "connect_catia"}


class WingMindServer(CATIAMCPServer):
    """One upstream router and one COM apartment for both tool families."""

    def __init__(self, read_only: bool = False) -> None:
        super().__init__(read_only=read_only)
        ensure_workspace()
        self.manager = CatiaManager(self.connection)
        self.wingmind = WingMindTools()
        self._new_docs: set[str] = set()
        for register in (
            register_session_tools, register_query_tools, register_modify_tools,
            register_measure_tools, register_build_solid_tools, register_build_assembly_tools,
            register_build_gsd_tools,
        ):
            register(self.wingmind, self.manager)
        self.register_module(self.wingmind, self.wingmind.read_only)

    def _workspace_arguments(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        path = arguments.get("file_path")
        if not isinstance(path, str) or not path:
            return arguments
        # Use the repository root even when another application launched the server.
        target = self.manager.assert_workspace_path(PROJECT_ROOT / path)
        if name in {"catia_save_document", "catia_screenshot", "catia_export"}:
            if target.is_relative_to(self.manager.versions_dir):
                raise CatiaWorkspaceError("版本目录由翼智管理，请另选保存位置。")
            if name == "catia_screenshot" and target.suffix.lower() not in {".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}:
                target = target.with_suffix(".jpg")
            if target.exists():
                raise CatiaWorkspaceError(f"目标文件已存在，请使用新文件名。{target.name}")
        return {**arguments, "file_path": str(target)}

    def _execute_tool(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        # Reject bad paths before any attempt to launch CATIA.
        if name in self._tool_router and name.startswith("catia_") and "file_path" in arguments:
            try:
                arguments = self._workspace_arguments(name, arguments)
            except (CatiaWorkspaceError, OSError, ValueError) as exc:
                return failure("WORKSPACE_PROTECTED", str(exc), "validate", False, name)
        return super()._execute_tool(name, arguments)

    def _check_active_document(self) -> str:
        doc = self.connection.active_document
        name = str(doc.Name)
        path = Path(str(doc.FullName))
        if path.is_absolute():
            target = self.manager.assert_workspace_path(path)
            if target.is_relative_to(self.manager.versions_dir):
                raise CatiaWorkspaceError("禁止直接编辑版本备份。")
        elif name not in self._new_docs:
            raise CatiaWorkspaceError("请先导入工作副本，或用本服务新建文档。")
        return name

    def _invoke_tool(self, module: Any, name: str, arguments: dict[str, Any]) -> Any:
        if module is self.wingmind:
            if name in _LOCAL:
                result = module.execute(name, arguments)
                if name in {"connect_catia", "get_status"}:
                    result.update(mcp_base="catia-v5-mcp-server", mcp_version=base_version,
                                  tool_count=len(self._tool_router), read_only=self.read_only)
                return result
            # Suppress modal save prompts only inside the workspace operation.
            self.connection.ensure_connected()
            app = self.connection.app
            alerts = app.DisplayFileAlerts
            try:
                app.DisplayFileAlerts = False
                return module.execute(name, arguments)
            finally:
                app.DisplayFileAlerts = alerts

        active = ""
        try:
            if name not in READ_ONLY_TOOLS and name not in _NEW_DOC and name not in _VIEW:
                active = self._check_active_document()
                if name.startswith("catia_sketch_") or name == "catia_close_sketch":
                    owner = getattr(self.sketcher_tools, "_sketch_part", None)
                    if owner is not None and str(owner.Parent.Name) != active:
                        raise CatiaWorkspaceError("当前文档已切换，请回到创建草图的文档再继续。")
        except CatiaWorkspaceError as exc:
            return failure("WORKSPACE_PROTECTED", str(exc), "validate", False, name)
        if name == "catia_disconnect":
            self._release_proxies()
        result = super()._invoke_tool(module, name, arguments)
        if name in _NEW_DOC:
            self._new_docs.add(str(self.connection.active_document.Name))
        elif name in {"catia_close_document", "catia_save_document"}:
            self._new_docs.discard(active)
        return result

    def _release_proxies(self) -> None:
        self.manager._caa = None
        self.sketcher_tools._active_factory = None
        self.sketcher_tools._active_sketch = None
        self.sketcher_tools._sketch_part = None
        self.gsd_tools._active_geoset_name = None
        self._new_docs.clear()

    async def close(self) -> None:
        await asyncio.get_running_loop().run_in_executor(self._executor, self._release_proxies)
        await super().close()


def main() -> None:
    parser = argparse.ArgumentParser(description="WingMind CATIA V5 MCP (stdio)")
    parser.add_argument("--read-only", action="store_true",
                        default=os.getenv("CATIA_MCP_READ_ONLY", "").strip().lower() in {"1", "true", "yes", "on"})
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, force=True)
    asyncio.run(WingMindServer(read_only=args.read_only).run())


if __name__ == "__main__":
    main()
