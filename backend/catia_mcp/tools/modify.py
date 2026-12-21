from __future__ import annotations

from typing import Any

from backend.catia_mcp.catia_core import CatiaManager
from backend.catia_mcp.registry import WingMindTools


def register_modify_tools(mcp: WingMindTools, mgr: CatiaManager) -> None:
    @mcp.tool()
    def set_parameters(part_name: str, updates: dict[str, float | int], reason: str = "") -> dict[str, Any]:
        """Atomically update parameters, rebuild CATIA part, measure delta, capture screenshot, and save version.
        Rolls back automatically if CATIA Update fails.
        """
        return mgr.set_parameters_atomic(part_name=part_name, updates=updates, reason=reason)
