from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from PySide6.QtGui import QImage

from backend.agents import graph
from backend.agents.llm import PlanningError
from backend.catia_mcp.visual_review import visible_openings
from backend.engineering.schemas import SolidBuildSpec
from backend.engineering.solid_review import review_solid


def wheel(bcd=380, explicit=False):
    return SolidBuildSpec.model_validate({
        "part_name": "wheel_test",
        "steps": [
            dict(name="Rim", op="pad", height_or_depth=180,
                 profile=dict(kind="ring", outer_diameter=600, inner_diameter=460)),
            dict(name="Web", op="pad", plane_offset=70, height_or_depth=40,
                 profile=dict(kind="circle", diameter=470)),
            dict(name="Hub", op="pad", plane_offset=110, height_or_depth=30,
                 profile=dict(kind="circle", diameter=210)),
            dict(name="Bore", op="hole", through_all=True, profile=dict(kind="circle", diameter=150)),
            dict(name="Mounting", op="pocket", plane_offset=110, height_or_depth=40, user_explicit=explicit,
                 profile=dict(kind="circular_holes", bolt_circle_diameter=bcd, hole_count=10, hole_diameter=22)),
        ],
    })


def test_wheel_only_checks_reachable_stock():
    assert review_solid(wheel()).passed
    # Same hole depth starting above the web can no longer reach the stock.
    miss = wheel()
    miss.steps[-1].plane_offset = 160
    assert not review_solid(miss).passed
    bad = review_solid(wheel(155))
    assert bad.issues[-1].rule_id == "BUILD-SOL-BOLT-03"
    assert bad.issues[-1].user_explicit is False
    assert review_solid(wheel(155, True)).issues[-1].user_explicit
    assert not review_solid(wheel(596)).passed


@pytest.fixture
def runner(tmp_path, monkeypatch):
    settings = {"agent": {"max_retries": 1, "require_human_approval": True},
                "paths": {"history_dir": str(tmp_path), "catalog_path": str(tmp_path / "catalog.json")}}
    monkeypatch.setattr(graph, "load_settings", lambda: settings)
    monkeypatch.setattr(graph, "EngineeringRAG", MagicMock)
    monkeypatch.setattr(graph, "EngineeringKG", MagicMock)
    agent = graph.WingAgentRunner(AsyncMock(), AsyncMock(), force_offline=True)
    agent.kg.query_context.return_value = {}
    agent.kg.record_run_case.return_value = None
    agent.rag.search.return_value = []
    agent.rag.extract_constraints.return_value = {}
    agent.llm = MagicMock()
    agent.llm.active_mode.return_value = "deepseek"
    agent.llm.route_intent.return_value = {"mode": "deepseek", "intent": "create_solid"}
    return agent


def test_reviewer_retries_inferred_dimensions_only(runner):
    async def run():
        runner.llm.generate_solid_spec.side_effect = [wheel(150), wheel(), wheel(150, True)]
        first = await runner.start_run("帮我做个机轮")
        assert first["awaiting_approval"] and first["iteration"] == 1
        assert first["plan"]["source"] == "deepseek" and len(first["history"]) == 2
        assert runner.llm.generate_solid_spec.call_args.kwargs["previous_spec"]["steps"][-1]["profile"]["bolt_circle_diameter"] == 150
        other = await runner.start_run("分度圆必须 150 mm")
        assert not other["awaiting_approval"] and other["errors"]
        runner.mcp.call_tool.assert_not_awaited()

    asyncio.run(run())


def test_reapproval_after_execution_failure_and_limit(runner):
    async def run():
        runner.llm.generate_solid_spec.return_value = wheel()
        runner.mcp.call_tool.return_value = {"ok": False, "error": "第 5 步未切入材料"}
        first = await runner.start_run("做个机轮")
        key = first["run_id"]
        retry = await runner.resume_run(key, "approve")
        assert retry["awaiting_approval"] and runner.mcp.call_tool.await_count == 1
        assert "第 5 步" in retry["history"][-1]["feedback"][0]
        failed = await runner.resume_run(key, "approve")
        assert not failed["awaiting_approval"] and failed["iteration"] == 2
        assert runner.mcp.call_tool.await_count == 2 and key not in runner.pending_runs
        assert (runner.history_dir / f"{key}.json").is_file()

    asyncio.run(run())


def test_manual_feedback_replaces_plan_without_writing(runner):
    async def run():
        runner.llm.generate_solid_spec.side_effect = [wheel(), wheel(400)]
        first = await runner.start_run("做个机轮")
        retry = await runner.resume_run(first["run_id"], "replan", "分度圆改成400")
        assert retry["awaiting_approval"]
        assert retry["history"][-1]["feedback"] == ["人工意见：分度圆改成400"]
        assert retry["plan"]["spec"]["steps"][-1]["profile"]["bolt_circle_diameter"] == 400
        runner.mcp.call_tool.assert_not_awaited()
        await runner.resume_run(first["run_id"], "reject")
        runner.mcp.call_tool.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("stage", ["route_intent", "generate_solid_spec"])
def test_api_failure_stops_and_archives(runner, stage):
    getattr(runner.llm, stage).side_effect = PlanningError("服务暂不可用")
    state = asyncio.run(runner.start_run("做个机轮"))
    assert state["planning_error"] and not state["awaiting_approval"]
    saved = json.loads((runner.history_dir / (state["run_id"]+".json")).read_text(encoding="utf-8"))
    assert saved["planning_error"] == "服务暂不可用" and saved["llm_mode"] == "deepseek"
    runner.mcp.call_tool.assert_not_awaited()


def test_assembly_dispatch(runner):
    async def run():
        components = [dict(part_name=name, steps=wheel().steps) for name in ("wheel_left", "wheel_right")]
        runner.llm.generate_solid_spec.return_value = SolidBuildSpec(part_name="pair", components=components)
        runner.mcp.call_tool.return_value = {
            "ok": True, "builder": "assembly", "part_name": "pair", "measure": {},
            "components": [{"part_name": comp["part_name"]} for comp in components],
        }
        state = await runner.start_run("装配两个零件")
        final = await runner.resume_run(state["run_id"], "approve")
        assert runner.mcp.call_tool.await_args.args[0] == "create_solid_assembly"
        assert final["exec_result"]["ok"] and not final["version_id"]
        assert runner.kg.sync_part.call_count == 2

    asyncio.run(run())


def test_top_view_counts_only_enclosed_openings():
    image = QImage(320, 320, QImage.Format.Format_RGBA8888)
    image.fill(0xff182036)
    assert visible_openings(image) is None
    for y in range(50, 270):
        for x in range(50, 270):
            if not (100 <= y <= 135 and (60 <= x <= 80 or 160 <= x <= 180)):
                image.setPixel(x, y, 0xffd8d8e0)
    assert visible_openings(image) == 2
