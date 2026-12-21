from __future__ import annotations

from typing import Any

from backend.catia_mcp.catia_core import CatiaManager
from backend.catia_mcp.registry import WingMindTools


def register_session_tools(mcp: WingMindTools, mgr: CatiaManager) -> None:
    @mcp.tool()
    def connect_catia(ensure_visible: bool = True) -> dict[str, Any]:
        """Connect to running CATIA V5 or launch it via COM."""
        return mgr.connect(ensure_visible=ensure_visible)

    @mcp.tool()
    def get_status() -> dict[str, Any]:
        """Return CATIA COM connection status and active document info."""
        return mgr.get_status()

    @mcp.tool()
    def open_part(part_name: str, activate: bool = True) -> dict[str, Any]:
        """Open a .CATPart or .CATProduct inside the protected workspace working copy."""
        doc, path, already_open = mgr.open_document(part_name, activate=activate)
        return {
            "ok": True,
            "name": str(doc.name),
            "file_path": str(path),
            "already_open": already_open,
        }

    @mcp.tool()
    def close_document(part_name: str, save: bool = False) -> dict[str, Any]:
        """Close an open CATIA document inside workspace."""
        closed = mgr.close_document(part_name, save=save)
        return {"ok": True, "closed": closed}

    @mcp.tool()
    def save_version(part_name: str, reason: str = "manual snapshot") -> dict[str, Any]:
        """Save current state of a part as a versioned backup."""
        doc, path, _ = mgr.open_document(part_name, activate=True)
        ver = mgr.ensure_baseline_version(doc, path)
        return {"ok": True, "part_name": path.stem, "baseline_version": ver}

    @mcp.tool()
    def list_versions(part_name: str = "") -> dict[str, Any]:
        """List saved versions for a part or all parts."""
        items: list[dict[str, Any]] = mgr.list_versions(part_name or None)
        return {"ok": True, "versions": items}

    @mcp.tool()
    def rollback_version(part_name: str, version_id: str = "") -> dict[str, Any]:
        """Rollback a part in workspace working copy to a previous saved version."""
        return mgr.rollback_version(part_name, version_id or None)

    @mcp.tool()
    def import_external_part(source_file: str) -> dict[str, Any]:
        """Safely copy an external .CATPart into workspace/imported/, scan via PyCatia, and register in catalog."""
        return mgr.import_external_part(source_file)
