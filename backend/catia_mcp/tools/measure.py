from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.catia_mcp.catia_core import CatiaManager
from backend.catia_mcp.registry import WingMindTools


def register_measure_tools(mcp: WingMindTools, mgr: CatiaManager) -> None:
    @mcp.tool()
    def measure_part(part_name: str) -> dict[str, Any]:
        """Measure volume, estimated mass, surface area, and COG of a CATPart."""
        doc, path, was_open = mgr.open_document(part_name, activate=False)
        try:
            meas = mgr.measure_part(doc)
            return {"ok": True, "part_name": path.stem, "measure": meas}
        finally:
            if not was_open:
                try:
                    doc.close()
                except Exception:
                    pass

    @mcp.tool()
    def capture_image(part_name: str, out_filename: str = "") -> dict[str, Any]:
        """Reframe and capture a PNG screenshot of a CATPart or CATProduct."""
        doc, path, _ = mgr.open_document(part_name, activate=True)
        fname = out_filename or f"{path.stem}.png"
        out_path = mgr.previews_dir / Path(fname).name
        saved = mgr.capture_image(doc, out_path)
        return {
            "ok": True,
            "part_name": path.stem,
            "file_path": saved,
        }
