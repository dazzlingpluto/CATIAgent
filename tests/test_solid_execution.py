"""Deterministic tests for the CATIA execution boundary. No COM instance required."""
from __future__ import annotations

import math
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.catia_mcp.tools import build_solid as builder  # noqa: E402
from backend.catia_mcp.tools.solid_sketch import expand_holes  # noqa: E402
from backend.engineering.schemas import ProfileSpec, SolidBuildSpec, SolidStep  # noqa: E402


def _round_blank(diameter: float, height: float) -> dict:
    return {
        "op": "pad", "name": "Base", "profile": {"kind": "circle", "diameter": diameter},
        "height_or_depth": height,
    }


def _part_doc(volumes_mm3):
    """Each update returns the supplied CATIA measurement, including no-op cuts."""
    doc = Mock()
    doc.part.name = "Part1"
    volumes = iter(volumes_mm3)
    part = doc.part

    def update():
        doc.product.analyze.volume = next(volumes)

    def new_feature(sketch, height):
        dim = SimpleNamespace(Name="Part1\\Limit", Value=height)
        return SimpleNamespace(DirectionOrientation=1, FirstLimit=SimpleNamespace(Dimension=dim))

    part.update.side_effect = update
    part.com_object.ShapeFactory.AddNewPad.side_effect = new_feature
    part.com_object.ShapeFactory.AddNewPocket.side_effect = new_feature
    part.parameters.create_dimension.side_effect = lambda name, unit, value: SimpleNamespace(name=name)
    part.parameters.get_name_to_use_in_relation.side_effect = lambda param: param.name
    return doc


def test_bottom_cut_corrects_a_noop_and_respects_user_direction():
    step = SolidStep(op="hole", profile=ProfileSpec(kind="circle", diameter=6), through_all=True)
    feature = SimpleNamespace(direction_orientation=1, first_limit=SimpleNamespace())
    doc = _part_doc([2000, 1900])
    after, info = builder._cut(Mock(), doc, doc.part, step, feature, 2.0)
    assert after == 1.9
    assert info["direction_corrected"] and info["direction"] == "negative"
    assert feature.direction_orientation == 1
    assert feature.first_limit.limit_mode == 2
    step.direction = "positive"
    doc = _part_doc([2000])
    with pytest.raises(ValueError, match="positive.*体积未变化"):
        builder._cut(Mock(), doc, doc.part, step, feature, 2.0)
    assert doc.part.update.call_count == 1


def test_wheel_checks_each_hole_not_just_total_volume():
    base = math.pi * 300**2 * 200
    bored = base - math.pi * 50**2 * 200
    bolt = math.pi * 9**2 * 200
    spec = SolidBuildSpec.model_validate({"steps": [
        _round_blank(600, 200),
        {"op": "pocket", "name": "Centre", "profile": {"kind": "circle", "diameter": 100},
         "height_or_depth": 220},
        {"op": "pocket", "name": "Bolts", "through_all": True,
         "profile": {"kind": "circular_holes", "hole_count": 5, "bolt_circle_diameter": 250,
                     "hole_diameter": 18}},
    ]})
    doc = _part_doc([base, bored, *(bored - n * bolt for n in range(1, 6))])
    result = builder.build_solid_geometry(Mock(), doc, spec)
    _, bore, bolts = result["features_created"]
    assert bore["direction"] == "positive"
    assert bolts["hole_count"] == 5
    assert all(h["volume_delta_cm3"] == pytest.approx(-bolt / 1000) for h in bolts["holes"])
    assert bolts["volume_after_cm3"] == pytest.approx(54723.40243288)
    assert doc.part.update.call_count == 7

    doc = _part_doc([base, bored, bored - bolt, bored - bolt, bored - bolt])
    with pytest.raises(ValueError, match="第 3 步 Bolts.*第 2/5 孔.*体积未变化"):
        builder.build_solid_geometry(Mock(), doc, spec)


def test_sketch_diameters_and_depth_parameters_are_shared():
    spec = SolidBuildSpec.model_validate({
        "parameters": [
            {"name": name, "display_name": name, "value": value, "min_val": 1, "max_val": 30}
            for name, value in (("Drill", 8), ("Depth", 10), ("Unused", 24))
        ],
        "steps": [
            _round_blank(80, 25),
            {"op": "pocket", "name": "Row", "plane_offset": 25, "height_or_depth": 10,
             "param_name": "Depth", "profile": {"kind": "linear_holes", "hole_count": 2,
             "spacing": 20, "hole_diameter": 8, "param_bindings": {"hole_diameter": "Drill"}}},
        ],
    })
    doc = _part_doc([120000, 119500, 119000])
    result = builder.build_solid_geometry(Mock(), doc, spec)
    assert result["unbound_parameters"] == ["Unused"]
    assert [p["semantic_name"] for p in result["param_map"]] == ["Base_Height", "Drill", "Depth"]
    assert doc.part.parameters.create_dimension.call_count == 2
    formulas = doc.part.relations.create_formula.call_args_list
    assert [call.args[-1] for call in formulas] == ["(Drill) / 2", "Depth"] * 2
    assert len({call.args[0] for call in formulas}) == 4
    assert all(h["direction"] == "negative" for h in result["features_created"][1]["holes"])


def test_hole_locations_include_center_and_start_angle():
    prof = ProfileSpec(kind="circular_holes", center_x=2, center_y=7, start_angle_deg=90,
                       hole_count=4, bolt_circle_diameter=20, hole_diameter=4)
    holes = expand_holes(prof)
    assert [h.center_x for h in holes] == pytest.approx([2, -8, 2, 12])
    assert [h.center_y for h in holes] == pytest.approx([17, 7, -3, 7])


def test_rejects_reversed_volume_change_and_nonmeasurement():
    doc = _part_doc([900, 1100, float("nan")])
    with pytest.raises(ValueError, match="加料后"):
        builder._rebuild(Mock(), doc, doc.part, "rib", 1.0)
    with pytest.raises(ValueError, match="切削后"):
        builder._rebuild(Mock(), doc, doc.part, "pocket", 1.0)
    with pytest.raises(ValueError, match="有效实体"):
        builder._rebuild(Mock(), doc, doc.part, "pad", 1.0)


def test_missed_cut_never_saves_or_closes_an_existing_part(tmp_path, monkeypatch):
    mgr = Mock()
    mgr.generated_dir = mgr.versions_dir = mgr.param_map_dir = mgr.previews_dir = tmp_path
    mgr.assert_workspace_path = lambda path: path
    existing = tmp_path / "Wheel.CATPart"
    existing.write_bytes(b"existing")
    mgr.list_part_files.return_value = [existing]
    mgr.find_open_document.side_effect = lambda path: path.stem == "Wheel_2"
    doc = _part_doc([200000, 200000, 200000])
    monkeypatch.setattr(builder, "PartDocument", lambda _: doc)
    result = builder.build_solid_part(mgr, {"part_name": "Wheel", "steps": [
        _round_blank(80, 40),
        {"op": "hole", "name": "Miss", "through_all": True,
         "profile": {"kind": "circle", "diameter": 5, "center_x": 100}},
    ]})
    assert not result["ok"] and "第 2 步 Miss" in result["error"]
    assert result["retryable"] is True
    assert result["part_name"] == "Wheel_3"
    assert existing.read_bytes() == b"existing"
    mgr.close_document.assert_not_called()
    doc.close.assert_called_once()
    doc.com_object.SaveAs.assert_not_called()
    mgr.register_part_in_catalog.assert_not_called()


def test_detail_seed_resolves_original_and_noop_detail_is_rejected(monkeypatch):
    doc = _part_doc([30000, 30000])
    spec = SolidBuildSpec.model_validate({"steps": [
        _round_blank(20, 100),
        {"op": "rect_pattern", "name": "Pattern", "seed": "Base"},
    ]})
    detail = Mock()
    monkeypatch.setattr(builder, "apply_detail", detail)
    with pytest.raises(ValueError, match="第 2 步 Pattern.*体积未变化"):
        builder.build_solid_geometry(Mock(), doc, spec)
    assert detail.call_args.args[-1]["Base"].name == "Base"


def test_rejects_missing_holes_in_native_pattern_but_handles_stepped_stock():
    blank = SolidStep.model_validate(_round_blank(120, 15))
    seed = SolidStep(name="Bolt", op="hole", profile=ProfileSpec(kind="circle", center_x=30, diameter=6))
    array = SolidStep(name="Row", op="circ_pattern", axis="z", count=6, seed="Bolt")
    history = [{"volume_delta_cm3": 169.65}, {"volume_delta_cm3": -0.424115}]
    builder._check_pattern([blank, seed], array, history, -0.424115 * 5)
    with pytest.raises(ValueError, match="新增 5 个.*越界或重叠"):
        builder._check_pattern([blank, seed], array, history, -0.424115 * 4)
    builder._check_pattern([blank, seed, blank], array, history, -0.424115 * 4)
    with pytest.raises(ValueError, match="方向不符"):
        builder._check_pattern([blank, seed], array, history, 0.424115 * 5)


def test_shaft_axis_uses_dispatch_not_pycatia_wrapper():
    spec = SolidBuildSpec.model_validate({"steps": [
        {"name": "Spindle", "op": "shaft", "revolve_axis": "x",
         "profile": {"kind": "polyline", "points": [[0, 0], [20, 0], [20, 8], [0, 8]]}},
    ]})
    doc = _part_doc([4021.24])
    builder.build_solid_geometry(Mock(), doc, spec)
    sketch = doc.part.main_body.sketches.add.return_value
    axis = sketch.open_edition.return_value.create_line.return_value
    assert axis.construction is True
    assert sketch.com_object.CenterLine is axis.com_object
    sketch.close_edition.assert_called_once()


def test_direct_build_rejects_invalid_plan_before_connecting():
    mgr = Mock()
    result = builder.build_solid_part(mgr, {"steps": [_round_blank(120, 0.1)]})
    assert result["ok"] is False
    assert result["review"]["issues"][0]["rule_id"] == "BUILD-SOL-THK"
    mgr.caa.documents.add.assert_not_called()
    mgr.find_open_document.assert_not_called()


def test_plane_offset_explicitly_shares_base_dimension():
    spec = SolidBuildSpec.model_validate({
        "parameters": [
            {"name": "Height", "display_name": "高度", "value": 10, "min_val": 2, "max_val": 30},
        ],
        "steps": [
            {**_round_blank(80, 10), "param_name": "Height"},
            {"op": "hole", "name": "Bore", "profile": {"kind": "circle", "diameter": 12},
             "plane_offset": 10, "plane_offset_param": "Height", "through_all": True},
        ],
    })
    doc = _part_doc([50265, 49134])
    result = builder.build_solid_geometry(Mock(), doc, spec)
    assert len(result["param_map"]) == 1
    formulas = doc.part.relations.create_formula.call_args_list
    assert [call.args[-1] for call in formulas] == ["Height", "Height"]
    offset = doc.part.hybrid_shape_factory.add_new_plane_offset.return_value
    assert formulas[1].args[-2] is offset.offset


def test_failed_file_save_is_not_a_geometry_retry(tmp_path, monkeypatch):
    mgr = Mock()
    mgr.generated_dir = mgr.versions_dir = mgr.param_map_dir = mgr.previews_dir = tmp_path
    mgr.assert_workspace_path = lambda path: path
    mgr.list_part_files.return_value = []
    mgr.find_open_document.return_value = None
    doc = _part_doc([200000])
    monkeypatch.setattr(builder, "PartDocument", lambda _: doc)
    result = builder.build_solid_part(mgr, {"part_name": "Blank", "steps": [_round_blank(80, 40)]})
    assert not result["ok"] and "保存" in result["error"]
    assert result["retryable"] is False
    mgr.register_part_in_catalog.assert_not_called()
    doc.close.assert_called_once()


def test_blind_holes_reuse_a_single_editable_depth_and_keep_names_unique():
    spec = SolidBuildSpec.model_validate({"steps": [
        _round_blank(90, 10),
        {"op": "pocket", "name": "Row", "height_or_depth": 2,
         "profile": {"kind": "linear_holes", "hole_count": 2, "spacing": 20, "hole_diameter": 8}},
        {"op": "pad", "name": "Row_01", "profile": {"kind": "circle", "diameter": 10}},
    ]})
    doc = _part_doc([63617, 63517, 63417, 63500])
    result = builder.build_solid_geometry(Mock(), doc, spec)
    assert [p["semantic_name"] for p in result["param_map"]] == ["Base_Height", "Row_Depth", "Row_01_Height"]
    assert result["features_created"][1]["holes"][0]["name"] != "Row_01"
    doc.part.relations.create_formula.assert_called_once()


def test_shared_part_design_constructors_use_the_supplied_part_and_sketch(monkeypatch):
    from catia_mcp.tools.part_design import PartDesignTools

    spies = {}
    for name in ("create_pad", "create_pocket", "create_revolution"):
        spies[name] = Mock(wraps=getattr(PartDesignTools, name))
        monkeypatch.setattr(PartDesignTools, name, staticmethod(spies[name]))

    spec = SolidBuildSpec(steps=[
        _round_blank(50, 10),
        {"op": "rib", "name": "Web", "profile": {"kind": "rectangle", "width": 20, "height": 5},
         "height_or_depth": 15},
        {"op": "pocket", "name": "Slot", "profile": {"kind": "slot", "width": 25, "height": 4}},
        {"op": "hole", "name": "Mount", "profile": {"kind": "circle", "diameter": 3, "center_y": 12}},
        {"op": "shaft", "name": "Boss", "revolve_axis": "x",
         "profile": {"kind": "polyline", "points": [[0, 0], [20, 0], [20, 8], [0, 8]]}},
        {"op": "groove", "name": "Recess", "revolve_axis": "x", "angle_deg": 180,
         "profile": {"kind": "polyline", "points": [[5, 5], [10, 5], [10, 9], [5, 9]]}},
    ])
    doc = _part_doc([20000, 22000, 21400, 21200, 24000, 23700])
    mgr = Mock()
    result = builder.build_solid_geometry(mgr, doc, spec)
    mgr.connect.assert_not_called()
    assert doc.part.com_object.InWorkObject is doc.part.main_body.com_object
    sketch = doc.part.main_body.sketches.add.return_value.com_object
    for spy in spies.values():
        assert spy.call_count == 2
        for call in spy.call_args_list:
            assert call.args[:2] == (doc.part.com_object, sketch)
            assert call.kwargs["body"] is doc.part.main_body.com_object
    assert [c.kwargs["cut"] for c in spies["create_revolution"].call_args_list] == [False, True]
    factory = doc.part.com_object.ShapeFactory
    factory.AddNewShaft.assert_called_once_with(sketch)
    factory.AddNewGroove.assert_called_once_with(sketch)
    assert factory.AddNewGroove.return_value.FirstAngle == 180
    assert result["features_created"][-1]["volume_delta_cm3"] == pytest.approx(-0.3)


@pytest.mark.parametrize("volume", [1000, 1200])
def test_groove_must_remove_material(volume):
    spec = SolidBuildSpec(steps=[
        _round_blank(50, 10),
        {"op": "groove", "name": "Recess", "profile": {
            "kind": "polyline", "points": [[15, 1], [25, 1], [25, 5], [15, 5]],
        }},
    ])
    doc = _part_doc([1000, volume])
    with pytest.raises(ValueError, match="第 2 步 Recess.*groove.*体积"):
        builder.build_solid_geometry(Mock(), doc, spec)
    doc.part.com_object.ShapeFactory.AddNewPocket.assert_not_called()


def test_standalone_part_design_keeps_absolute_axis_and_parameter_fallback():
    from catia_mcp.tools.part_design import PartDesignTools

    class NativeGroove:
        Name = "Groove.1"
        angle = SimpleNamespace(Value=0.0)

        @property
        def FirstAngle(self):
            return self.angle

    connection = Mock()
    part = connection.get_active_part.return_value
    sketch = connection.get_active_part_body.return_value.Sketches.Item.return_value
    groove = NativeGroove()
    part.ShapeFactory.AddNewGroove.return_value = groove
    tools = PartDesignTools(connection)
    result = tools.execute("catia_groove", {"angle": 120, "sketch_name": "Sketch.1"})
    assert "Groove.1" in result
    assert groove.FirstAngle.Value == 120
    sketch.GeometricElements.Item.assert_called_once_with("AbsoluteAxis")
    sketch.GeometricElements.Item.return_value.GetItem.assert_called_once_with("VDirection")
    assert groove.RevoluteAxis is part.CreateReferenceFromObject.return_value
    part.UpdateObject.assert_called_once_with(groove)
