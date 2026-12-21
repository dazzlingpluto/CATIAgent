from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.agents.graph import WingAgentRunner  # noqa: E402
from backend.catia_mcp.client import CatiaMCPClient  # noqa: E402


def test_desktop_window_offscreen_instantiates() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from desktop.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    win = MainWindow(force_offline=True, auto_connect=False)
    try:
        assert win.tabs.count() == 5
        assert win.models_tab.parts_list.count() >= 22
        assert win.knowledge_tab.rag.stats()["total_chunks"] >= 20
        assert win.knowledge_tab.kg.stats()["total_nodes"] >= 20
        assert win.cockpit_tab.send_btn.isEnabled()
        assert win.cockpit_tab.mic_btn.isEnabled()
    finally:
        win.close()
        app.processEvents()


def test_offline_agent_pycatia_e2e() -> None:
    async def _run() -> None:
        events = []

        async def _emit(evt: dict) -> None:
            events.append(evt)

        client = CatiaMCPClient()
        runner = WingAgentRunner(mcp_client=client, emitter=_emit, force_offline=True)
        assert runner.llm.active_mode() == "offline_demo"
        try:
            st = await client.call_tool("connect_catia", {"ensure_visible": True})
            assert st.get("connected") is True
            assert st.get("engine") == "pycatia"

            # 1. Query
            r1 = await runner.start_run("起落架翼肋能调哪些参数？现在多重？")
            assert "Web_Thickness" in r1["answer"]

            # 2. Rule Interception (must NOT touch CATIA)
            r2 = await runner.start_run("把起落架翼肋的壁厚改成 0.5 mm")
            assert r2.get("awaiting_approval") is False
            assert r2["reviews"]["process"]["passed"] is False
            assert r2["reviews"]["process"]["issues"][0]["suggestion"] == 2.0

            # 3. Valid Modify + Human Approve + Live PyCatia Rebuild
            r3 = await runner.start_run("把起落架翼肋的壁厚改成 8 mm")
            assert r3.get("awaiting_approval") is True
            res3 = await runner.resume_run(r3["run_id"], action="approve")
            assert res3["exec_result"]["ok"] is True
            assert res3["exec_result"]["volume_delta_cm3"] < -10.0
            after_png = res3["artifacts"].get("after_screenshot_path", "")
            assert after_png and Path(after_png).exists()

            # 4. Rollback to baseline v000
            rb = await client.call_tool("rollback_version", {"part_name": "gear_rib", "version_id": "v000"})
            assert rb.get("ok") is True
            assert abs(rb["measure_after"]["volume_cm3"] - 274.4803) < 0.5
        finally:
            await client.stop()

    asyncio.run(_run())
