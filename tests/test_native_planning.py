"""Plan validation, cancellation, changed targets and partial failure without CATIA."""
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from backend import config
from backend.agents.planner import offline, prepare, step
from desktop.worker import AgentWorker


def schema(*names):
    return [{"name": "catia_"+n, "inputSchema": {"type": "object"}} for n in names]


@pytest.mark.parametrize("request_text, expected", [
    ("查看当前零件的参数", ["get_parameters"]),
    ("测量体积、质量和重心", ["get_inertia"]),
    ("检查装配树和装配约束", ["list_components", "list_constraints"]),
    ("测量 Face.1 和 Face.2 的距离", ["measure_distance"]),
    ("切换到俯视图并截图", ["set_view", "screenshot"]),
    ("把「Thickness」改为 20 mm", ["set_parameter", "update_part"]),
    ("导出STEP和STL", ["export", "export"]),
    ("将当前工程图导出 PDF", ["export"]),
    ("导出 STEP，生成三视图并导出 PDF", ["export", "new_drawing", "drawing_add_view",
                                        "drawing_projection_view", "drawing_projection_view", "export"]),
    ("创建一个圆柱", ["new_part", "create_sketch", "sketch_circle", "close_sketch", "pad", "fit_all"]),
    ("生成三视图工程图并导出 PDF", ["new_drawing", "drawing_add_view", "drawing_projection_view",
                                "drawing_projection_view", "export"]),
])
def test_offline_steps(request_text, expected):
    calls = offline(request_text)["steps"]
    assert [s["tool"] for s in calls] == ["catia_"+x for x in expected]


@pytest.mark.parametrize("question", ["如何创建圆柱？", "如何查看参数？", "不要导出 STEP", "你好"])
def test_questions_do_not_modify(question):
    assert "steps" not in offline(question)


@pytest.mark.parametrize("question", ["创建圆柱，直径 -1", "新建内径50外径35的圆筒",
                                      "新建法兰盘，均布8个孔", "导出文件", "删除当前文档"])
def test_unsupported_or_invalid_requests(question):
    with pytest.raises(ValueError):
        offline(question)


def test_dimensions_and_hole_count():
    steps = offline("新建法兰盘，外径120，厚15，中心孔40，分度圆85，均布6个直径10的螺栓孔")["steps"]
    radii = [s["arguments"]["radius"] for s in steps if s["tool"] == "catia_sketch_circle"]
    assert radii == [60, 20] + [5]*6
    assert steps[-2]["arguments"]["height"] == 15
    solid = offline("新建长方体，长度120，宽度40，高度16")["steps"]
    assert solid[2]["arguments"] == {"width": 120, "height": 40}
    assert solid[-2]["arguments"] == {"height": 16}


def test_unknown_or_bad_arguments_never_reach_catia():
    tools = [{"name": "catia_pad", "inputSchema": {
        "type": "object", "properties": {"height": {"type": "number"}}, "required": ["height"],
    }}]
    for item in (step("missing"), step("pad"), step("pad", height="5"), step("pad", height=float("nan")),
                 step("pad", height=2, extra=True), {"tool": "unrelated_api", "arguments": {}}):
        with pytest.raises(ValueError):
            prepare({"steps": [item]}, tools)
    assert prepare({"steps": [step("pad", height=2)]}, tools)["steps"][0]["arguments"]["height"] == 2


def test_input_paths_are_bound_by_user_and_outputs_are_new(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "folder", lambda key: tmp_path / key)
    part = tmp_path / "part.CATPart"
    part.touch()
    tools = schema("open_document", "export", "save_document", "add_component", "new_product")
    with pytest.raises(ValueError):
        prepare({"steps": [step("open_document", file_path=str(part))]}, tools)
    with pytest.raises(ValueError):
        prepare({"steps": [step("add_component", file_path=str(part))]}, tools)
    plan = prepare({"steps": [step("export", file_path="../../other.stp")]}, tools, str(part))
    assert plan["steps"][0]["arguments"]["file_path"] == str(part)
    assert Path(plan["steps"][1]["arguments"]["file_path"]).parent == tmp_path/"exports"
    plan = prepare(offline("新建装配并插入组件", True), tools, str(part))
    assert [s["tool"] for s in plan["steps"]] == ["catia_new_product", "catia_add_component"]
    assert plan["steps"][1]["arguments"] == {"file_path": str(part)}


def worker_and_log():
    worker = AgentWorker(force_offline=True)
    client = Mock(is_started=True)
    worker._mcp = client
    client.list_tool_definitions = AsyncMock(return_value=schema(
        "get_active_document_info", "get_parameters", "set_parameter", "update_part", "fit_all",
        "new_part", "create_sketch", "sketch_circle", "close_sketch", "pad", "export",
    ))
    calls, events = [], []
    worker.event_received.connect(events.append)
    client.active = "Fixture.CATPart"
    client.failure = ""
    async def call(name, args):
        calls.append(name)
        if name == client.failure:
            return {"ok": False, "error": "CATIA failed"}
        if name == "catia_get_active_document_info":
            return {"ok": True, "name": client.active}
        if name == "catia_new_part":
            client.active = "Part2.CATPart"
        return {"ok": True, "raw": "success"}
    client.call_tool = AsyncMock(side_effect=call)
    return worker, calls, events


@pytest.mark.parametrize("action", ["cancel", "change", "execute", "failure"])
def test_edit_guard_and_single_use_approval(action):
    worker, calls, events = worker_and_log()
    async def run():
        await worker._plan("把「Height」改为 30", [], "")
        assert events[-1]["type"] == "approval" and events[-1]["target"] == "Fixture.CATPart"
        assert calls == ["catia_get_active_document_info"]
        if action == "change":
            worker._mcp.active = "Other.CATPart"
        if action == "failure":
            worker._mcp.failure = "catia_set_parameter"
        await worker._decide(action != "cancel")
        assert worker.pending is None
        with pytest.raises(ValueError):
            await worker._decide(True)
    asyncio.run(run())
    assert events[-1]["type"] == "answer"
    assert calls.count("catia_set_parameter") == int(action in ("execute", "failure"))
    assert calls.count("catia_update_part") == int(action == "execute")
    if action == "change":
        assert "已切换" in events[-1]["text"]
    if action == "failure":
        assert "CATIA failed" in events[-1]["text"]


def test_read_only_run_has_no_confirmation():
    worker, calls, events = worker_and_log()
    asyncio.run(worker._plan("查看当前零件参数", [], ""))
    assert calls[0] == "catia_get_parameters"
    assert events[-1]["text"] == "success" and worker.pending is None


def test_new_part_and_partial_failure():
    worker, calls, events = worker_and_log()
    async def run():
        await worker._plan("创建直径60 mm、高30 mm的圆柱，然后导出 STEP", [], "")
        assert not calls and worker.pending
        worker._mcp.failure = "catia_pad"
        await worker._decide(True)
    asyncio.run(run())
    assert calls[0] == "catia_new_part"
    assert calls[-1] == "catia_pad"
    assert "之前的操作" in events[-1]["text"]


def test_existing_destination_blocks_export(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "folder", lambda key: tmp_path)
    worker, calls, events = worker_and_log()
    async def run():
        await worker._plan("导出 STEP", [], "")
        target = Path(worker.pending[0][0]["arguments"]["file_path"])
        target.write_bytes(b"original")
        await worker._decide(True)
        assert target.read_bytes() == b"original"
    asyncio.run(run())
    assert "catia_export" not in calls and "已存在" in events[-1]["text"]
