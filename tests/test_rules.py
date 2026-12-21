from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.agents.llm import DualLLMClient  # noqa: E402
from backend.engineering.rule_checker import RuleChecker  # noqa: E402
from backend.engineering.schemas import OperationItem, PlanJSON, ValueWithSource  # noqa: E402


def test_gear_rib_valid_thickness_passes() -> None:
    checker = RuleChecker()
    plan = PlanJSON(
        intent="modify",
        part="gear_rib",
        operations=[
            OperationItem(
                op="set_parameter",
                name="Web_Thickness",
                value=ValueWithSource(v=8.0, unit="mm", source="user"),
                user_explicit=True,
            )
        ],
    )
    res = checker.check_plan(plan)
    assert res.passed is True
    assert res.issues == []


def test_gear_rib_too_thin_intercepted() -> None:
    checker = RuleChecker()
    plan = PlanJSON(
        intent="modify",
        part="gear_rib",
        operations=[
            OperationItem(
                op="set_parameter",
                name="Web_Thickness",
                value=ValueWithSource(v=0.5, unit="mm", source="user"),
                user_explicit=True,
            )
        ],
    )
    res = checker.check_plan(plan)
    assert res.passed is False
    assert any(iss.rule_id in ("BOUNDS-Web_Thickness", "RIB-T-01") for iss in res.issues)
    assert any(iss.suggestion == 2.0 for iss in res.issues)


def test_non_whitelisted_param_rejected() -> None:
    checker = RuleChecker()
    plan = PlanJSON(
        intent="modify",
        part="gear_rib",
        operations=[
            OperationItem(
                op="set_parameter",
                name="Boss_Height",  # editable=False in gear_rib.yaml
                value=ValueWithSource(v=25.0, unit="mm", source="user"),
                user_explicit=True,
            )
        ],
    )
    res = checker.check_plan(plan)
    assert res.passed is False
    assert res.issues[0].rule_id == "SYS-WL-01"


def test_missing_source_rejected() -> None:
    checker = RuleChecker()
    plan = PlanJSON(
        intent="modify",
        part="gear_rib",
        operations=[
            OperationItem(
                op="set_parameter",
                name="Web_Thickness",
                value=ValueWithSource(v=8.0, unit="mm", source="   "),
                user_explicit=False,
            )
        ],
    )
    res = checker.check_plan(plan)
    assert res.passed is False
    assert res.issues[0].rule_id == "SYS-SRC-01"


def test_offline_llm_routing_and_planning() -> None:
    llm = DualLLMClient()
    routed = llm._heuristic_route("把起落架翼肋的壁厚改成 0.5 mm", ["gear_rib", "aileron_rib"])
    assert routed["intent"] == "modify"
    assert routed["part"] == "gear_rib"

    pmap = RuleChecker().load_param_map("gear_rib")
    assert pmap is not None
    plan = llm._heuristic_plan(
        user_query="把起落架翼肋的壁厚改成 0.5 mm",
        part_name="gear_rib",
        editable_params=[p for p in pmap["parameters"] if p.get("editable")],
        errors=[],
        iteration=0,
    )
    assert len(plan.operations) == 1
    assert plan.operations[0].name == "Web_Thickness"
    assert plan.operations[0].value is not None
    assert plan.operations[0].value.v == 0.5
    assert plan.operations[0].user_explicit is True
