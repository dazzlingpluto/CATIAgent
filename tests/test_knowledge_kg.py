from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.agents.graph import WingAgentRunner  # noqa: E402
from backend.kg import EngineeringKG  # noqa: E402
from backend.knowledge import EngineeringRAG  # noqa: E402


def test_rag_indexing_search_and_custom_entry(tmp_path: Path) -> None:
    docs_copy = tmp_path / "docs"
    docs_copy.mkdir(parents=True, exist_ok=True)
    src_docs = PROJECT_ROOT / "backend" / "knowledge" / "docs"
    for md in src_docs.glob("*.md"):
        (docs_copy / md.name).write_text(md.read_text(encoding="utf-8"), encoding="utf-8")

    rag = EngineeringRAG(
        chroma_dir=tmp_path / "chroma",
        docs_dir=docs_copy,
        param_map_dir=PROJECT_ROOT / "config" / "param_map",
        rules_path=PROJECT_ROOT / "config" / "rules" / "rules.yaml",
    )
    st = rag.stats()
    assert st["total_chunks"] >= 20

    # 1. Wall thickness spec query
    hits_thick = rag.search("翼肋最小壁厚规范", top_k=4)
    assert len(hits_thick) >= 1
    assert any(h["category"] in ("K1", "RULES") for h in hits_thick)
    constraints = rag.extract_constraints(hits_thick)
    assert "Web_Thickness" in constraints
    assert constraints["Web_Thickness"]["min"] == 2.0

    # 2. Alloy material density query
    hits_mat = rag.search("7075 铝合金密度和屈服强度", top_k=3)
    assert any(h["category"] == "K2" and "2810" in h["content"] for h in hits_mat)

    # 3. GSD troubleshooting query
    hits_gsd = rag.search("ThickSurface 曲面加厚失败原因", top_k=3)
    assert any(h["category"] == "K5" for h in hits_gsd)

    # 4. Add custom entry and verify immediate retrieval
    res = rag.add_custom_entry(
        title="钛合金紧固件扭矩规范",
        category="K7",
        content="TC4 钛合金高锁螺栓 M8 安装拧紧力矩推荐 24~28 N·m（经验值）。",
        source="K7/总装工艺手册",
    )
    assert res["ok"] is True
    hits_custom = rag.search("TC4 钛合金高锁螺栓扭矩", top_k=3)
    assert any("24~28" in h["content"] for h in hits_custom)


def test_kg_seeding_query_and_case_persistence(tmp_path: Path) -> None:
    kg_file = tmp_path / "kg.json"
    kg = EngineeringKG(
        kg_path=kg_file,
        catalog_path=PROJECT_ROOT / "workspace" / "catalog" / "model_catalog.json",
        param_map_dir=PROJECT_ROOT / "config" / "param_map",
        rules_path=PROJECT_ROOT / "config" / "rules" / "rules.yaml",
    )
    st = kg.stats()
    assert st["parts"] >= 22
    assert st["constraints"] >= 6
    assert st["design_cases"] >= 4

    ctx = kg.query_context("gear_rib", "起落架翼肋壁厚和相邻零件", intent="modify")
    adj_names = {a["part_name"] for a in ctx["adjacent_parts"]}
    assert "rib_beams" in adj_names
    assert "gear_door" in adj_names
    assert len(ctx["constraints"]) >= 1
    assert len(ctx["failure_warnings"]) >= 1
    assert "Part:gear_rib" in ctx["hit_node_ids"]

    # Record a new rejected case and verify reload persistence
    rec = kg.record_run_case(
        {
            "run_id": "test_run_reject_01",
            "intent": "modify",
            "user_query": "把副翼翼肋截切偏移改成 2 mm",
            "target": {"part": "aileron_rib"},
            "reviews": {
                "process": {
                    "passed": False,
                    "issues": [
                        {
                            "rule_id": "RIB-OFF-01",
                            "parameter": "Rib_Cut_Offset",
                            "message": "偏移 2.0 低于安全区间 [6.0, 20.0]",
                            "suggestion": 6.0,
                        }
                    ],
                }
            },
        }
    )
    assert rec is not None
    assert rec["status"] == "rejected"

    kg2 = EngineeringKG(kg_path=kg_file)
    cases = kg2.list_cases(status_filter="failure")
    assert any(c["run_id"] == "test_run_reject_01" for c in cases)


class _DummyMCP:
    async def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "get_status":
            return {"connected": False}
        return {"ok": True}


def test_langgraph_rag_kg_integration(tmp_path: Path) -> None:
    async def _run() -> None:
        events: list[dict[str, Any]] = []

        async def _emit(evt: dict[str, Any]) -> None:
            events.append(evt)

        runner = WingAgentRunner(mcp_client=_DummyMCP(), emitter=_emit, force_offline=True)  # type: ignore[arg-type]
        # Redirect runner's RAG, KG, and history to isolated temp directory
        docs_copy = tmp_path / "docs"
        docs_copy.mkdir(parents=True, exist_ok=True)
        for md in (PROJECT_ROOT / "backend" / "knowledge" / "docs").glob("*.md"):
            (docs_copy / md.name).write_text(md.read_text(encoding="utf-8"), encoding="utf-8")
        runner.rag = EngineeringRAG(
            chroma_dir=tmp_path / "chroma",
            docs_dir=docs_copy,
            param_map_dir=PROJECT_ROOT / "config" / "param_map",
            rules_path=PROJECT_ROOT / "config" / "rules" / "rules.yaml",
        )
        runner.kg = EngineeringKG(
            kg_path=tmp_path / "kg.json",
            catalog_path=PROJECT_ROOT / "workspace" / "catalog" / "model_catalog.json",
            param_map_dir=PROJECT_ROOT / "config" / "param_map",
            rules_path=PROJECT_ROOT / "config" / "rules" / "rules.yaml",
        )
        runner.history_dir = tmp_path / "history"
        runner.history_dir.mkdir(parents=True, exist_ok=True)

        # 1. Knowledge & adjacency query
        res1 = await runner.start_run("起落架翼肋的壁厚规范是多少？有哪些相邻零件？")
        assert any(e["type"] == "knowledge_hits" for e in events)
        assert "rib_beams" in res1["answer"]
        assert "出处" in res1["answer"]

        # 2. Rule interception persists failure case into KG
        events.clear()
        res2 = await runner.start_run("把起落架翼肋的壁厚改成 0.5 mm")
        assert res2["reviews"]["process"]["passed"] is False
        assert any(e["type"] == "kg_updated" for e in events)
        assert any(c["run_id"] == res2["run_id"] for c in runner.kg.list_cases(status_filter="failure"))

    asyncio.run(_run())
