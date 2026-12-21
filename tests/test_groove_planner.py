"""Offline tests for the CATIA revolution-cut plan and measured case feedback."""

import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents.llm import DualLLMClient, PlanningError
from backend.engineering.schemas import CUT_OPS, REVOLVE_OPS, SolidBuildSpec, SolidStep
from backend.engineering.solid_review import review_solid
from backend.knowledge.modeling_cases import load_cases, modeling_cases


@pytest.fixture
def offline():
    return DualLLMClient(force_offline=True)


def test_two_grooves_cut_into_the_pulley_rim(offline):
    query = "生成一个双槽皮带轮，外径120 mm，轴孔20 mm，轮缘宽30 mm，辐板上均布6个直径10 mm的减重孔"
    assert offline.route_intent(query, [])["intent"] == "create_solid"
    plan = offline.generate_solid_spec(query)
    assert review_solid(plan).passed
    assert [s.op for s in plan.steps] == ["shaft", "groove", "groove", "pocket"]
    assert "groove" in CUT_OPS & REVOLVE_OPS
    blank, rear, front, web = plan.steps
    assert all(s.revolve_axis == "y" and s.plane == "xy" for s in (blank, rear, front))
    for step, center in ((rear, -7), (front, 7)):
        radii, axial = zip(*step.profile.points)
        assert min(radii) == 54 < 60 < max(radii)
        assert (min(axial) + max(axial)) / 2 == center
    assert web.plane == "zx" and web.plane_offset == 6 and web.through_all
    assert web.profile.hole_count == 6 and web.profile.hole_diameter == 10
    assert plan.parameters[0].name == web.profile.param_bindings["hole_diameter"]
    assert modeling_cases(query, {})[0]["family"] == "pulley"


def test_pulley_scales_cutters_and_support_together(offline):
    spec = offline.generate_solid_spec("生成双槽带轮，外径240，轮缘宽45，轴孔36，4个直径16的减轻孔")
    blank, groove, _, holes = spec.steps
    assert blank.profile.points[0][0] == 18
    assert min(x for x, _ in groove.profile.points) == 108
    assert holes.plane_offset == 9
    assert holes.profile.hole_count == 4 and holes.profile.hole_diameter == 16
    assert review_solid(spec).passed
    with pytest.raises(PlanningError, match="轴孔"):
        offline.generate_solid_spec("生成双槽皮带轮，外径120，轴孔80")


def test_single_groove_is_centered_even_when_the_query_mentions_the_hub(offline):
    plan = offline.generate_solid_spec("新建带轮毂的单槽滑轮")
    assert [s.op for s in plan.steps] == ["shaft", "groove", "pocket"]
    assert sorted(y for x, y in plan.steps[1].profile.points) == [-5, -2, 2, 5]


def test_ring_groove_on_stepped_shaft(offline):
    query = "新建带环槽的阶梯轴，大端直径50，大端长80，小端直径32，小端长40，槽宽8，槽深2"
    spec = offline.generate_solid_spec(query)
    assert review_solid(spec).passed
    assert spec.steps[1].profile.points == [[23, 36], [26, 36], [26, 44], [23, 44]]
    assert len(offline.generate_solid_spec("新建阶梯轴").steps) == 1
    with pytest.raises(PlanningError, match="槽深"):
        offline.generate_solid_spec("新建带环槽的阶梯轴，槽深21")


def test_groove_cannot_be_the_base_or_through_cut():
    groove = load_cases()["grooved_shaft"]["steps"][1]
    review = review_solid(SolidBuildSpec(steps=[groove]))
    assert "BUILD-SOL-BASE" in {i.rule_id for i in review.issues}
    with pytest.raises(ValidationError):
        SolidStep(**groove, through_all=True)
    with pytest.raises(ValidationError):
        SolidStep(op="groove")


@pytest.mark.parametrize("invalid,rule", [
    ({"angle_deg": 0}, "ANGLE"), ({"angle_deg": 361}, "ANGLE"),
    ({"param_name": "Depth"}, "BIND"),
    ({"profile": {"kind": "polyline", "points": [[-5, 0], [1, 0], [1, 4]]}}, "AXIS"),
    ({"profile": {"kind": "centered_rectangle", "width": 8, "height": 6}}, "AXIS"),
])
def test_invalid_revolution_cuts_are_rejected(invalid, rule):
    base, groove = load_cases()["grooved_shaft"]["steps"]
    review = review_solid(SolidBuildSpec(steps=[base, {**groove, **invalid}]))
    assert "BUILD-SOL-" + rule in {i.rule_id for i in review.issues}


def test_two_stage_planner_repairs_a_missing_groove_without_network(offline, monkeypatch):
    rows = load_cases()["pulley"]["steps"]
    response = Mock(side_effect=[
        {"family": "pulley", "components": ["双槽"]},
        {"steps": rows[:2]}, {"steps": rows},
    ])
    monkeypatch.setattr(offline, "active_mode", lambda: "deepseek")
    monkeypatch.setattr(offline, "_deepseek_json", response)
    spec = offline.generate_solid_spec("新建一个双槽皮带轮")
    assert sum(s.op == "groove" for s in spec.steps) == 2
    sent = json.loads(response.call_args.args[1])
    assert "groove" in sent["correction"]
    assert sent["modeling_cases"][0]["example_steps"] == rows


def test_case_learning_rejects_additive_grooves(tmp_path):
    run_id = "20261201_100000_123abc"
    for delta, expected in [(1, []), (-1, ["shaft → groove"])]:
        record = {
            "user_query": "带环槽的阶梯轴",
            "plan": {"spec": {"steps": [{"op": "shaft"}, {"op": "groove"}]}},
            "exec_result": {"ok": True, "builder": "solid", "features_created": [
                {"op": "shaft", "volume_delta_cm3": 20}, {"op": "groove", "volume_delta_cm3": delta},
            ]},
        }
        (tmp_path / f"{run_id}.json").write_text(json.dumps(record), encoding="utf-8")
        case, = modeling_cases(record["user_query"], {"history_dir": str(tmp_path)}, [{"run_id": run_id}])
        assert case["measured_feature_chains"] == expected
