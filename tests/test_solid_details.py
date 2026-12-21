"""Exercise the installed PyCatia wrappers with mock COM objects, without CATIA."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from pycatia.enumeration.enums import CatMeasurableName
from pycatia.mec_mod_interfaces.part_document import PartDocument
from pycatia.system_interfaces.any_object import AnyObject

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.catia_mcp.tools.solid_details import apply_detail, resolve_face
from backend.engineering.schemas import SolidStep


def _document(*boundaries):
    com = Mock()
    com.Selection.Count2 = len(boundaries)
    com.Selection.Item2.side_effect = lambda i: SimpleNamespace(Reference=boundaries[i - 1])
    com.Part.CreateReferenceFromObject.side_effect = lambda obj: obj
    doc = PartDocument(com)
    # The SPA coordinate getters normally invoke CATIA's embedded VBA engine.
    doc.spa_workbench = Mock()
    doc.spa_workbench.return_value.get_measurable.side_effect = lambda ref: ref.com_object
    return doc, doc.part, doc.part.main_body


def _line(z1, z2):
    edge = Mock(geometry_name=CatMeasurableName.CatMeasurableLine)
    edge.get_points_on_curve.return_value = (0, 0, z1, 0, 0, (z1 + z2) / 2, 0, 0, z2)
    return edge


def _circle(z):
    edge = Mock(geometry_name=CatMeasurableName.CatMeasurableCircle)
    edge.get_axis.return_value = (0, 0, -1)
    edge.get_center.return_value = (20, 0, z)
    return edge


def _face(z, area):
    face = Mock(geometry_name=CatMeasurableName.CatMeasurablePlane, area=area)
    face.get_plane.return_value = (0, 0, z, 1, 0, 0, 0, 1, 0)
    return face


def test_fillet_uses_only_vertical_edges_in_the_given_body():
    a, b = _line(0, 20), _line(20, 0)
    doc, part, body = _document(_circle(0), a, _circle(20), b)
    step = SolidStep(op="fillet", edge_selector="vertical", radius=3, name="R3")
    feature = apply_detail(doc, part, body, step, {})
    create = part.com_object.ShapeFactory.AddNewSolidEdgeFilletWithConstantRadius
    create.assert_called_once_with(a, 0, 3.0)
    create.return_value.AddObjectToFillet.assert_called_once_with(b)
    assert feature.name == "R3"
    doc.com_object.Selection.Add.assert_called_once_with(body.com_object)
    assert doc.com_object.Selection.method_calls[-1] == call.Clear()


@pytest.mark.parametrize("selector, index", [("top", 1), ("bottom", 0)])
def test_equal_length_chamfers_on_end_circles(selector, index):
    ends = [_circle(-8), _circle(8)]
    doc, part, body = _document(*ends, _line(8, -8))
    step = SolidStep(op="chamfer", edge_selector=selector, distance=1.5)
    apply_detail(doc, part, body, step, {})
    part.com_object.ShapeFactory.AddNewChamfer.assert_called_once_with(ends[index], 1, 0, 0, 1.5, 1.5)


def test_bottom_fillet_excludes_coincident_hidden_sketch_edges():
    sketch, rim, inner = _circle(0), _circle(0), _circle(0)
    sketch.DisplayName = "Selection_WireREdge:(Wire:(Brp:(Sketch.1;1)))"
    doc, part, body = _document(sketch, rim, inner, _circle(100))
    apply_detail(doc, part, body, SolidStep(op="fillet", edge_selector="bottom"), {})
    fillet = part.com_object.ShapeFactory.AddNewSolidEdgeFilletWithConstantRadius
    fillet.assert_called_once_with(rim, 0, 2.0)
    fillet.return_value.AddObjectToFillet.assert_called_once_with(inner)


def test_indexed_chamfer_uses_one_based_order_and_preserves_all_targets():
    a, b = Mock(), Mock()
    doc, part, body = _document(a, b)
    apply_detail(doc, part, body, SolidStep(op="chamfer", edge_indices=[2, 1]), {})
    create = part.com_object.ShapeFactory.AddNewChamfer
    assert create.call_args.args[0] is b
    create.return_value.AddElementToChamfer.assert_called_once_with(a)
    doc.spa_workbench.assert_not_called()


def test_shell_prefers_highest_horizontal_face_and_largest_on_tie():
    top = _face(12, 5)
    vertical = _face(50, 10)
    vertical.get_plane.return_value = (0, 0, 50, 0, 1, 0, 0, 0, 1)
    doc, part, body = _document(_face(0, 100), top, _face(12, 3), vertical)
    apply_detail(doc, part, body, SolidStep(op="shell", thickness=2.5), {})
    part.com_object.ShapeFactory.AddNewShell.assert_called_once_with(top, 2.5, 0.0)
    assert resolve_face(doc, part, body, 4).com_object is vertical
    with pytest.raises(ValueError, match="1~4"):
        resolve_face(doc, part, body, 5)


def test_invalid_selection_fails_before_creating_any_feature():
    doc, part, body = _document(_circle(0))
    with pytest.raises(ValueError, match="vertical"):
        apply_detail(doc, part, body, SolidStep(op="fillet", edge_selector="vertical"), {})
    with pytest.raises(ValueError, match="1~1"):
        apply_detail(doc, part, body, SolidStep(op="chamfer", edge_indices=[1, 2]), {})
    assert not part.com_object.ShapeFactory.method_calls


def test_rectangular_pattern_directions_follow_plane_letters():
    doc, part, body = _document()
    hsf = part.com_object.HybridShapeFactory
    first, second = Mock(), Mock()
    hsf.AddNewLinePtDir.side_effect = [first, second]
    step = SolidStep(op="rect_pattern", seed="B", count=3, count_y=2, spacing=8, spacing_y=6, plane="zx")
    seed = AnyObject(Mock())
    apply_detail(doc, part, body, step, {"B": seed})
    assert hsf.AddNewDirectionByCoord.call_args_list == [call(0, 0, 1), call(1, 0, 0)]
    part.com_object.ShapeFactory.AddNewRectPattern.assert_called_once_with(
        seed.com_object, 3, 2, 8, 6, 1, 1, first, second, True, True, 0.0
    )
    assert part.com_object.InWorkObject is body.com_object


def test_circular_pattern_uses_global_axis_and_includes_seed():
    doc, part, body = _document()
    hsf = part.com_object.HybridShapeFactory
    step = SolidStep(op="circ_pattern", seed="A", count=6, axis="y")
    seed = AnyObject(Mock())
    result = apply_detail(doc, part, body, step, {"A": seed})
    hsf.AddNewDirectionByCoord.assert_called_once_with(0, 1, 0)
    part.com_object.ShapeFactory.AddNewCircPattern.assert_called_once_with(
        seed.com_object, 1, 6, 1, 60, 1, 1, hsf.AddNewPointCoord.return_value,
        hsf.AddNewLinePtDir.return_value, True, 0, True
    )
    assert result.radial_alignment is True
    with pytest.raises(ValueError, match="seed"):
        apply_detail(doc, part, body, step, {})


def test_mirror_is_anchored_to_current_body_and_requested_datum():
    doc, part, body = _document()
    apply_detail(doc, part, body, SolidStep(op="mirror", plane="yz"), {})
    part.com_object.ShapeFactory.AddNewMirror.assert_called_once_with(part.com_object.OriginElements.PlaneYZ)
    with pytest.raises(ValueError, match="seed"):
        apply_detail(doc, part, body, SolidStep(op="mirror", seed="OnePad"), {})
