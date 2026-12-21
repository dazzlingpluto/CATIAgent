from __future__ import annotations

from typing import Any

from backend.catia_mcp.catia_core import CatiaManager
from backend.catia_mcp.registry import WingMindTools


def register_query_tools(mcp: WingMindTools, mgr: CatiaManager) -> None:
    @mcp.tool()
    def list_parts() -> dict[str, Any]:
        """List all .CATPart files available across generated, imported, and example workspace folders."""
        items = mgr.list_part_files_with_groups()
        return {"ok": True, "parts": items}

    @mcp.tool()
    def get_assembly_tree(product_name: str = "wing_iyi.CATProduct") -> dict[str, Any]:
        """Return the hierarchical assembly tree of the wing product."""
        tree = mgr.get_assembly_tree(product_name)
        return {"ok": True, "tree": tree}

    @mcp.tool()
    def list_features(part_name: str) -> dict[str, Any]:
        """List Bodies and HybridBodies features for a CATPart."""
        doc, path, was_open = mgr.open_document(part_name, activate=False)
        try:
            feats = mgr.get_part_features(doc)
            return {"ok": True, "part_name": path.stem, "features": feats}
        finally:
            if not was_open:
                try:
                    doc.close()
                except Exception:
                    pass

    @mcp.tool()
    def list_parameters(part_name: str, numeric_only: bool = True) -> dict[str, Any]:
        """List parameters in a CATPart."""
        doc, path, was_open = mgr.open_document(part_name, activate=False)
        try:
            params = mgr.get_part_parameters(doc)
            if numeric_only:
                params = [p for p in params if p["is_numeric"]]
            return {"ok": True, "part_name": path.stem, "count": len(params), "parameters": params}
        finally:
            if not was_open:
                try:
                    doc.close()
                except Exception:
                    pass

    @mcp.tool()
    def get_parameter(part_name: str, param_name: str) -> dict[str, Any]:
        """Read a single parameter value from a CATPart."""
        doc, path, was_open = mgr.open_document(part_name, activate=False)
        try:
            pobj = mgr.find_parameter(doc, param_name)
            return {
                "ok": True,
                "part_name": path.stem,
                "name": str(pobj.name),
                "value": pobj.com_object.Value,
                "value_str": str(pobj.value_as_string()),
            }
        finally:
            if not was_open:
                try:
                    doc.close()
                except Exception:
                    pass
