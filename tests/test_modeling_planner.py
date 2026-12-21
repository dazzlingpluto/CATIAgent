"""Offline tests of planning, sanitization and the handoff to geometric review."""
from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from backend.agents import llm as module
from backend.agents.llm import DualLLMClient, PlanningError
from backend.engineering.schemas import SolidBuildSpec
from backend.engineering.solid_review import review_solid
from backend.knowledge.modeling_cases import load_cases, modeling_cases


@pytest.fixture(autouse=True)
def offline_network(monkeypatch):
    monkeypatch.setattr(module, "OpenAI", lambda **kw: pytest.fail("No network in planner tests"))
    monkeypatch.setattr(module, "load_settings", lambda: {"llm": {"demo_mode": False, "api_key": "mock"}})


BRIEF = {
    "family": "wheel", "components": ["轮辋", "辐板", "轮毂", "轴孔"],
    "constraints": ["外径 600 mm"], "assumptions": ["轮宽 180 mm"], "checks": ["轴孔贯通"],
}


def test_planning_uses_two_stages_and_preserves_previous_spec(monkeypatch):
    client = DualLLMClient()
    plan = {"part_name": "wheel", "steps": load_cases()["wheel"]["steps"]}
    response = Mock(side_effect=[BRIEF, plan, plan])
    monkeypatch.setattr(client, "_deepseek_json", response)
    query = "生成一个外径600的汽车轮子"
    spec = client.generate_solid_spec(
        query,
        rag_knowledge=[{"source": "NACA", "content": "unrelated"}],
        kg_cases={"failure_warnings": [{
            "user_query": "轮子 PRIVATE", "root_cause": "有孔未切入", "summary": r"C:\Users\private\file",
        }]},
    )
    assert spec.design_brief == BRIEF
    assert spec.case_sources == ["轮辋、辐板和轮毂"]
    assert review_solid(spec).passed
    assert response.call_count == 2
    first, second = [json.loads(call.args[1]) for call in response.call_args_list]
    assert "example_steps" not in first["case_notes"][0]
    assert second["design_brief"] == BRIEF
    assert second["modeling_cases"][0]["example_steps"] == plan["steps"]
    assert "PRIVATE" not in str(response.call_args_list)
    assert "private" not in str(response.call_args_list)
    assert "unrelated" not in str(response.call_args_list)

    client.generate_solid_spec(query, iteration=1, previous_spec=spec.model_dump(), errors=["孔位越界"])
    assert response.call_count == 3
    repair = json.loads(response.call_args.args[1])
    assert repair["previous_spec"]["steps"][-1]["name"] == "Web_Windows"
    assert repair["previous_errors"] == ["孔位越界"]
    assert repair["design_brief"] == BRIEF


@pytest.mark.parametrize("method,args", [
    ("route_intent", ("新建法兰", [])),
    ("generate_plan", ("厚度改成5", "plate", {}, {}, [])),
    ("generate_surface_spec", ("创建 NACA 放样曲面",)),
    ("generate_solid_spec", ("新建法兰",)),
])
def test_online_transport_and_schema_failures_are_explicit(monkeypatch, method, args):
    client = DualLLMClient()
    response = Mock(side_effect=TimeoutError("do-not-display"))
    monkeypatch.setattr(client, "_deepseek_json", response)
    with pytest.raises(PlanningError, match="超时") as exc:
        getattr(client, method)(*args)
    assert "do-not-display" not in str(exc.value)
    response.side_effect = None
    response.reset_mock()
    response.return_value = {}
    with pytest.raises(PlanningError, match="校验失败"):
        getattr(client, method)(*args)
    assert response.call_count == 2
    assert "correction" in json.loads(response.call_args.args[1])


def test_invalid_second_stage_is_corrected_without_template(monkeypatch):
    client = DualLLMClient()
    plan = {"part_name": "wheel", "steps": load_cases()["wheel"]["steps"]}
    response = Mock(side_effect=[BRIEF, {"steps": [{"op": "unknown"}]}, plan])
    monkeypatch.setattr(client, "_deepseek_json", response)
    result = client.generate_solid_spec("新建机轮")
    assert result.part_name == "wheel"
    correction = json.loads(response.call_args.args[1])
    assert "steps.0.op" in correction["correction"]
    assert correction["design_brief"] == BRIEF


def test_human_revision_updates_brief_and_receives_old_features(monkeypatch):
    client = DualLLMClient()
    initial = SolidBuildSpec(part_name="wheel", steps=load_cases()["wheel"]["steps"], design_brief=BRIEF)
    revised = {**BRIEF, "constraints": ["安装孔改为六个"]}
    result = initial.model_dump(exclude_defaults=True)
    result["steps"][-2]["profile"]["hole_count"] = 6
    response = Mock(side_effect=[revised, result])
    monkeypatch.setattr(client, "_deepseek_json", response)
    new = client.generate_solid_spec(
        "生成一个车轮", errors=["人工意见：安装孔改为六个"], previous_spec=initial.model_dump(), iteration=1,
    )
    assert new.design_brief == revised
    assert new.steps[-2].profile.hole_count == 6
    assert response.call_count == 2
    for call in response.call_args_list:
        ctx = json.loads(call.args[1])
        assert ctx["user_feedback"] == ["安装孔改为六个"]
        assert ctx["previous_errors"] == []
        assert ctx["previous_spec"]["steps"][-2]["profile"]["hole_count"] == 10
        assert "design_brief" not in ctx["previous_spec"]


def test_wheel_profile_check_is_limited_to_whole_generic_wheels(monkeypatch):
    client = DualLLMClient()
    disk = {"steps": [
        {"op": "pad", "name": "Disk", "profile": {"kind": "circle", "diameter": 300}, "height_or_depth": 80},
        {"op": "hole", "name": "Axis", "profile": {"kind": "circle", "diameter": 40}, "through_all": True},
    ]}
    response = Mock(side_effect=[BRIEF, disk, {"steps": load_cases()["wheel"]["steps"]}])
    monkeypatch.setattr(client, "_deepseek_json", response)
    assert len(client.generate_solid_spec("生成一个汽车轮子").steps) == 8
    assert "截面变化" in json.loads(response.call_args.args[1])["correction"]
    for query in ("做一个车轮的轮辋", "新建轮胎", "设计安装支架", "支架适配汽车轮子",
                  "只做轮毂", "车轮支架", "设置外径300的机轮", "简化的汽车轮子", "车轮轴承", "flywheel"):
        assert not module._generic_wheel(query)
    assert not module._is_assembly("新建带装配孔的装配支架")
    assert "bracket" in DualLLMClient(force_offline=True).generate_solid_spec("新建一个车轮支架").part_name


def test_assembly_must_return_independent_components(monkeypatch):
    client = DualLLMClient()
    query = "新建轮毂与轮胎总成"
    plan = DualLLMClient(force_offline=True).generate_solid_spec(query)
    response = Mock(side_effect=[BRIEF, plan.components[0].as_part().model_dump(), plan.model_dump()])
    monkeypatch.setattr(client, "_deepseek_json", response)
    result = client.generate_solid_spec(query)
    assert "components" in json.loads(response.call_args.args[1])["correction"]
    assert len(result.components) == 2
    assert result.case_sources == ["轮辋、辐板和轮毂"]


def test_online_requires_key_and_demo_is_explicit(monkeypatch):
    settings = {"llm": {"demo_mode": False, "api_key": ""}}
    monkeypatch.setattr(module, "load_settings", lambda: settings)
    client = DualLLMClient()
    with pytest.raises(PlanningError, match="API Key"):
        client.route_intent("生成一个法兰", [])
    settings["llm"]["demo_mode"] = True
    assert client.route_intent("生成一个法兰", [])["mode"] == "offline_demo"
    with pytest.raises(PlanningError, match="没有匹配"):
        client.generate_solid_spec("生成一台洗衣机")


def test_offline_wheel_and_assembly():
    client = DualLLMClient(force_offline=True)
    wheel = client.generate_solid_spec("生成一个飞机起落架轮子的模型，外径500，宽120，轴孔100")
    assert review_solid(wheel).passed
    assert len(wheel.steps) == 8
    assert wheel.steps[1].profile.outer_diameter == 500
    assert wheel.steps[0].height_or_depth == 120
    bore = next(s for s in wheel.steps if s.name == "Axle_Bore")
    assert bore.profile.diameter == 100 and bore.user_explicit
    assert bore.through_all and bore.profile.param_bindings["diameter"] == "Bore_Diameter"
    assembly = client.generate_solid_spec("生成轮毂和轮胎总成，外径700，轮宽240")
    assert review_solid(assembly).passed
    assert not assembly.steps and len(assembly.components) == 2
    hub, tire = assembly.components
    assert tire.steps[0].profile.inner_diameter == hub.steps[1].profile.outer_diameter
    assert tire.translation[2] + tire.steps[0].height_or_depth / 2 == hub.steps[0].height_or_depth / 2
    with pytest.raises(PlanningError, match="装配"):
        client.generate_solid_spec("创建多零件支架装配")


@pytest.mark.parametrize("query,family", [
    ("生成一个轮子", "wheel"), ("法兰盘", "flange"), ("副翼翼肋", "rib"), ("角支架", "bracket"),
])
def test_case_is_relevant_and_buildable_under_static_checks(query, family):
    case, = modeling_cases(query, {})
    assert case["family"] == family
    assert review_solid(SolidBuildSpec(steps=case["example_steps"])).passed
    assert not modeling_cases("普通长方体", {})


def test_local_cases_expose_only_feature_types_and_audited_warnings(tmp_path):
    catalog = {"parts": {"wheel": {"features": {"bodies": [{"shapes": [
        {"type": "Shaft", "name": "PRIVATE"}, {"type": "Pocket"}, {"type": "PRIVATE"},
    ]}]}}}}
    catalog_file = tmp_path / "catalog.json"
    catalog_file.write_text(json.dumps(catalog), encoding="utf-8")
    record = {
        "user_query": "PRIVATE", "reviews": {"process": {"issues": []}},
        "plan": {"spec": {"steps": [
            {"op": "pad", "profile": {"diameter": 600}, "height_or_depth": 200},
            {"op": "pocket"},
        ]}},
        "exec_result": {"measure": {"volume_cm3": 56548.6678}},
    }
    run_id = load_cases()["wheel"]["history"][-1]
    (tmp_path / f"{run_id}.json").write_text(json.dumps(record), encoding="utf-8")
    case, = modeling_cases("wheel", {"catalog_path": str(catalog_file), "history_dir": str(tmp_path)})
    assert case["observed_feature_types"] == ["Shaft → Pocket"]
    assert "体积未变" in case["historical_warnings"][0]
    assert "PRIVATE" not in str(case)
    assert run_id not in str(case)


def test_case_learning_uses_measured_features_only(tmp_path):
    run_id = "20260101_112233_a3b121"
    record = {
        "user_query": "生成轮子 PRIVATE",
        "plan": {"spec": {"steps": [{"op": "pad"}, {"op": "hole"}]}},
        "exec_result": {"ok": True, "builder": "solid", "features_created": [
            {"op": "pad", "name": "PRIVATE", "volume_delta_cm3": 100},
            {"op": "hole", "name": "PRIVATE", "volume_delta_cm3": 0},
        ]},
    }
    path = tmp_path / f"{run_id}.json"

    def learn():
        path.write_text(json.dumps(record), encoding="utf-8")
        case, = modeling_cases("车轮", {"history_dir": str(tmp_path)}, [{"run_id": run_id}])
        assert "PRIVATE" not in str(case)
        return case["measured_feature_chains"]

    assert not learn()
    record["exec_result"]["features_created"][1]["volume_delta_cm3"] = -2
    assert learn() == ["pad → hole"]
