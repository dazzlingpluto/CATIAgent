from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.catia_mcp.catia_core import CatiaManager  # noqa: E402
from backend.config import load_settings, resolve_path  # noqa: E402


def main() -> int:
    settings = load_settings()
    catalog_path = resolve_path(settings["paths"]["catalog_path"])
    catalog_path.parent.mkdir(parents=True, exist_ok=True)

    mgr = CatiaManager()
    conn = mgr.connect(ensure_visible=True)
    print(f"[scan] Connected to CATIA: {conn['caption']} (open docs: {conn['docs_open']})")

    # 1. Scan assembly tree
    assembly_name = settings["paths"].get("assembly_name", "wing_iyi.CATProduct")
    assembly_tree = {}
    try:
        assembly_tree = mgr.get_assembly_tree(assembly_name)
        doc_asm, _, was_open = mgr.open_document(assembly_name, activate=True)
        asm_png = mgr.previews_dir / "wing_iyi.png"
        try:
            mgr.capture_image(doc_asm, asm_png)
        except Exception as exc:
            print(f"[scan] Warning: assembly screenshot failed: {exc}")
        if not was_open:
            doc_asm.close()
        print(f"[scan] Assembly tree scanned: {assembly_name}")
    except Exception as exc:
        print(f"[scan] Warning: assembly scan failed: {exc}")

    # 2. Scan every .CATPart in workspace working copy
    part_files = mgr.list_part_files()
    print(f"[scan] Found {len(part_files)} .CATPart files in {mgr.working_copy_dir}")

    parts_data: dict[str, dict] = {}
    for idx, pfile in enumerate(part_files, 1):
        stem = pfile.stem
        print(f"[scan] ({idx}/{len(part_files)}) Scanning {pfile.name} ...", flush=True)
        doc, _, was_open = mgr.open_document(pfile.name, activate=True)
        try:
            features = mgr.get_part_features(doc)
            params = mgr.get_part_parameters(doc)
            meas = mgr.measure_part(doc)
            png_path = mgr.previews_dir / f"{stem}.png"
            try:
                mgr.capture_image(doc, png_path)
            except Exception as exc:
                print(f"   screenshot skipped: {exc}")

            numeric_params = [p for p in params if p["is_numeric"] and not p["read_only"]]
            parts_data[stem] = {
                "part_name": stem,
                "file_name": pfile.name,
                "file_path": str(pfile),
                "preview_url": f"/workspace/previews/{stem}.png" if png_path.exists() else "",
                "features": features,
                "measure": meas,
                "parameter_count": len(params),
                "numeric_parameter_count": len(numeric_params),
                "parameters": params,
            }
            print(
                f"   params={len(params)} (numeric={len(numeric_params)}), "
                f"vol={meas['volume_cm3']} cm3, est_mass={meas['mass_g']} g"
            )
        finally:
            if not was_open:
                try:
                    doc.close()
                except Exception:
                    pass

    catalog = {
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
        "assembly_name": assembly_name,
        "assembly_preview_url": "/workspace/previews/wing_iyi.png",
        "assembly_tree": assembly_tree,
        "part_count": len(parts_data),
        "parts": parts_data,
    }
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[scan] Saved catalog to {catalog_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
