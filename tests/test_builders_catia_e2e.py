from __future__ import annotations

import asyncio
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.agents.graph import WingAgentRunner  # noqa: E402
from backend.catia_mcp.client import CatiaMCPClient  # noqa: E402
from backend.config import load_settings, resolve_path  # noqa: E402


def _cleanup_test_part(part_name: str) -> None:
    if not part_name:
        return
    settings = load_settings()
    for folder_key in ("generated_dir", "imported_dir", "previews_dir"):
        d = resolve_path(settings["paths"][folder_key])
        for f in d.glob(f"{part_name}*"):
            try:
                f.unlink()
            except Exception:
                pass
    vdir = resolve_path(settings["paths"]["versions_dir"]) / part_name
    if vdir.exists():
        shutil.rmtree(vdir, ignore_errors=True)
    pm = resolve_path(settings["paths"]["param_map_dir"]) / f"{part_name}.yaml"
    if pm.exists():
        pm.unlink()
    cpath = resolve_path(settings["paths"]["catalog_path"])
    if cpath.exists():
        cat = json.loads(cpath.read_text(encoding="utf-8"))
        if part_name in cat.get("parts", {}):
            del cat["parts"][part_name]
            cat["part_count"] = len(cat["parts"])
            cpath.write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")


def test_solid_gsd_and_import_catia_e2e() -> None:
    async def _run() -> None:
        events: list[dict] = []

        async def _emit(evt: dict) -> None:
            events.append(evt)

        client = CatiaMCPClient()
        runner = WingAgentRunner(mcp_client=client, emitter=_emit, force_offline=True)
        assert runner.llm.active_mode() == "offline_demo"

        created_parts: list[str] = []
        tmp_dir = Path(tempfile.mkdtemp(prefix="wingmind_ext_"))
        try:
            st = await client.call_tool("connect_catia", {"ensure_visible": True})
            assert st.get("connected") is True

            # 1. Natural-language SOLID part generation (Flange) + follow-up modification
            r_solid = await runner.start_run(
                "新建一个法兰盘：外径 120 mm，厚 15 mm，中心孔 40 mm，分度圆 85 mm 均布 6 个直径 10 mm 螺栓孔"
            )
            assert r_solid.get("awaiting_approval") is True
            res_solid = await runner.resume_run(r_solid["run_id"], action="approve")
            ex_solid = res_solid["exec_result"]
            assert ex_solid.get("ok") is True, f"Solid build failed: {ex_solid}"
            flange_name = ex_solid["part_name"]
            created_parts.append(flange_name)
            vol_15 = ex_solid["measure"]["volume_cm3"]
            net_area_mm2 = math.pi * (60**2 - 20**2 - 6 * 5**2)
            assert math.isclose(vol_15, net_area_mm2 * 15 / 1000, abs_tol=1e-4)
            assert Path(ex_solid["screenshot_path"]).exists()

            # Follow-up modification on the newly generated part ("刚才生成零件")
            r_mod = await runner.start_run("把刚才生成零件的厚度改成 20 mm")
            assert r_mod.get("awaiting_approval") is True
            res_mod = await runner.resume_run(r_mod["run_id"], action="approve")
            ex_mod = res_mod["exec_result"]
            assert ex_mod.get("ok") is True, f"Follow-up modify failed: {ex_mod}"
            vol_20 = ex_mod["measure_after"]["volume_cm3"]
            assert math.isclose(vol_20, net_area_mm2 * 20 / 1000, abs_tol=1e-4)

            await client.call_tool("close_document", {"part_name": flange_name, "save": False})

            # 2. Natural-language GSD SURFACE part generation (NACA 2412 loft + ThickSurface)
            r_surf = await runner.start_run(
                "用 NACA 2412 翼型生成一段根弦 300 mm、梢弦 180 mm、展长 600 mm、后掠 15 度的机翼蒙皮，加厚 2 mm"
            )
            assert r_surf.get("awaiting_approval") is True
            res_surf = await runner.resume_run(r_surf["run_id"], action="approve")
            ex_surf = res_surf["exec_result"]
            assert ex_surf.get("ok") is True, f"GSD build failed: {ex_surf}"
            wing_name = ex_surf["part_name"]
            created_parts.append(wing_name)
            assert ex_surf["chain_summary"]["points_count"] >= 30
            assert ex_surf["chain_summary"]["curves_count"] == 2
            assert ex_surf["measure"]["volume_cm3"] > 50.0
            assert Path(ex_surf["screenshot_path"]).exists()
            vol_skin_2 = ex_surf["measure"]["volume_cm3"]

            # Follow-up modification of GSD Skin_Thickness (2.0 -> 3.0 mm)
            r_mod_s = await runner.start_run("把刚才生成零件的厚度改成 3 mm")
            assert r_mod_s.get("awaiting_approval") is True
            res_mod_s = await runner.resume_run(r_mod_s["run_id"], action="approve")
            ex_mod_s = res_mod_s["exec_result"]
            assert ex_mod_s.get("ok") is True, f"GSD thickness modify failed: {ex_mod_s}"
            assert ex_mod_s["measure_after"]["volume_cm3"] > vol_skin_2

            await client.call_tool("close_document", {"part_name": wing_name, "save": False})

            # 3. External arbitrary .CATPart import
            src_sample = resolve_path("动力翼段catia文件/aileron_pin.CATPart")
            ext_file = tmp_dir / "external_custom_pin.CATPart"
            shutil.copy2(src_sample, ext_file)
            imp = await client.call_tool("import_external_part", {"source_file": str(ext_file)})
            assert imp.get("ok") is True, f"Import failed: {imp}"
            assert imp["part_name"] == "external_custom_pin"
            created_parts.append("external_custom_pin")
            assert imp["measure"]["volume_cm3"] > 10.0
            assert imp["editable_count"] >= 1
        finally:
            await client.stop()
            for pname in created_parts:
                _cleanup_test_part(pname)
            shutil.rmtree(tmp_dir, ignore_errors=True)

    asyncio.run(_run())
