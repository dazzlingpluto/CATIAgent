"""Real CATIA regression tests. Opt in with WINGMIND_CATIAGEOM=1.

Use a running CATIA V5 session. The tests create temporary unsaved documents,
close only those documents, and never publish a part, preview or catalog entry.
"""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.engineering.schemas import SolidBuildSpec  # noqa: E402
from backend.engineering.solid_review import review_solid  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("WINGMIND_CATIAGEOM") != "1",
    reason="Requires a running CATIA V5 session and WINGMIND_CATIAGEOM=1",
)


@pytest.fixture
def scene():
    import pythoncom
    import win32com.client
    from pycatia.in_interfaces.application import Application
    from pycatia.mec_mod_interfaces.part_document import PartDocument

    from backend.catia_mcp.catia_core import CatiaManager

    pythoncom.CoInitialize()
    try:
        app = Application(win32com.client.GetActiveObject("CATIA.Application"))
        previous = app.active_document if app.documents.count else None
        alerts = app.display_file_alerts
        try:
            app.display_file_alerts = False
            fresh = app.documents.add("Part")
            try:
                yield CatiaManager(), PartDocument(fresh.com_object)
            finally:
                fresh.close()
        finally:
            app.display_file_alerts = alerts
            if previous is not None:
                previous.activate()
    finally:
        pythoncom.CoUninitialize()


def _build(scene, steps, mm3, parameters=()):
    from backend.catia_mcp.tools.build_solid import build_solid_geometry

    mgr, doc = scene
    spec = SolidBuildSpec(steps=steps, parameters=[
        {"name": name, "display_name": name, "value": value, "min_val": 1.0, "max_val": 1000.0}
        for name, value in parameters
    ])
    review = review_solid(spec)
    assert review.passed, review.issues
    result = build_solid_geometry(mgr, doc, spec)
    assert len(result["features_created"]) == len(steps)
    assert doc.product.analyze.volume == pytest.approx(mm3, rel=1e-7, abs=1e-3)
    return result


def _disc(name, diameter, height, z=0, **extra):
    return {
        "op": "pad", "name": name, "plane_offset": z, "height_or_depth": height,
        "profile": {"kind": "circle", "diameter": diameter}, **extra,
    }


def _ring(name, outer, inner, height, z=0):
    return {
        "op": "pad", "name": name, "plane_offset": z, "height_or_depth": height,
        "profile": {"kind": "ring", "outer_diameter": outer, "inner_diameter": inner},
    }


def _bore(diameter, depth, **extra):
    return {
        "op": "pocket", "name": "Bore", "height_or_depth": depth,
        "profile": {"kind": "circle", "diameter": diameter}, **extra,
    }


def _bolts(pcd, diameter, count, depth, z=0, start=0, **extra):
    return {
        "op": "pocket", "name": "Bolts", "plane_offset": z, "height_or_depth": depth,
        "profile": {"kind": "circular_holes", "bolt_circle_diameter": pcd, "hole_diameter": diameter,
                    "hole_count": count, "start_angle_deg": start}, **extra,
    }


@pytest.mark.parametrize("steps,parameters,mm3", [
    pytest.param(
        [_disc("Base", 600, 200), _bore(100, 220), _bolts(250, 18, 5, 220)], [],
        math.pi * (300**2 - 50**2 - 5 * 9**2) * 200, id="car-wheel",
    ),
    pytest.param(
        [_ring("Tire", 600, 440, 200), _ring("Hub", 460, 180, 160, 20), _bolts(300, 20, 6, 200)], [],
        math.pi * ((300**2 - 220**2) * 200 + (220**2 - 90**2 - 6 * 10**2) * 160),
        id="landing-gear-ring",
    ),
    pytest.param(
        [_ring("Rim", 600, 460, 180), _disc("Web", 470, 40, 70), _disc("Hub", 210, 30, 110),
         _bore(150, 200, param_name="Bore_Diameter"),
         _bolts(380, 22, 10, 40, 110, 18, param_name="Bolt_Circle_Diameter")],
        [("Bore_Diameter", 150), ("Bolt_Circle_Diameter", 380)],
        math.pi * ((300**2 - 230**2) * 180 + (230**2 - 75**2 - 10 * 11**2) * 40
                   + (105**2 - 75**2) * 30),
        id="landing-gear-web",
    ),
])
def test_wheel_volumes(scene, steps, parameters, mm3):
    result = _build(scene, steps, mm3, parameters)
    holes = result["features_created"][-1]["holes"]
    assert len(holes) == steps[-1]["profile"]["hole_count"]
    assert all(h["volume_delta_cm3"] < 0 for h in holes)
    for hole in holes[1:]:
        assert hole["volume_delta_cm3"] == pytest.approx(holes[0]["volume_delta_cm3"], rel=1e-7)


def test_bound_top_support_and_hole_diameters_follow_edits(scene):
    body = _disc("Base", 100, 15, param_name="Height")
    body["profile"]["param_bindings"] = {"diameter": "Outer"}
    holes = _bolts(60, 8, 6, 15, z=15, through_all=True, plane_offset_param="Height")
    holes["profile"]["param_bindings"] = {"hole_diameter": "Drill"}
    result = _build(scene, [body, holes], math.pi * (50**2 - 6 * 4**2) * 15,
                    [("Height", 15), ("Outer", 100), ("Drill", 8)])
    assert not result["unbound_parameters"]
    mgr, doc = scene
    params = {entry["semantic_name"]: entry["catia_name"] for entry in result["param_map"]}
    for key, value in (("Height", 22), ("Outer", 110), ("Drill", 10)):
        mgr.find_parameter(doc, params[key]).com_object.Value = float(value)
    doc.part.update()
    assert doc.product.analyze.volume == pytest.approx(math.pi * (55**2 - 6 * 5**2) * 22, rel=1e-7)


def test_stepped_shaft(scene):
    _build(scene, [
        {"op": "shaft", "name": "Spindle", "revolve_axis": "x", "profile": {
            "kind": "polyline", "points": [[0, 0], [110, 0], [110, 13], [60, 13], [60, 20], [0, 20]],
        }},
    ], math.pi * (20**2 * 60 + 13**2 * 50))


@pytest.mark.parametrize("angle", [180, 360])
def test_shaft_with_external_groove(scene, angle):
    # The cutting profile extends beyond the stock radius. Only material
    # between radii 15 and 20 is removed from the six-millimetre band.
    removed = math.pi * (20**2 - 15**2) * 6 * angle / 360
    result = _build(scene, [
        {"op": "shaft", "name": "Spindle", "revolve_axis": "y", "profile": {
            "kind": "polyline", "points": [[0, 0], [20, 0], [20, 60], [0, 60]],
        }},
        {"op": "groove", "name": "Recess", "revolve_axis": "y", "angle_deg": angle, "profile": {
            "kind": "polyline", "points": [[15, 22], [22, 22], [22, 28], [15, 28]],
        }},
    ], math.pi * 20**2 * 60 - removed)
    assert result["features_created"][-1]["volume_delta_cm3"] == pytest.approx(-removed / 1000)


_PLATE = {
    "op": "pad", "name": "Plate", "height_or_depth": 12,
    "profile": {"kind": "centered_rectangle", "width": 80, "height": 60},
}
_BOSS = {**_disc("Boss", 6, 20), "profile": {"kind": "circle", "diameter": 6, "center_x": 10}}
_PATTERN_MM3 = 57600 + 6 * math.pi * 3**2 * (20 - 12)


@pytest.mark.parametrize("steps,mm3", [
    pytest.param([_PLATE, {"op": "fillet", "name": "Round", "edge_selector": "vertical", "radius": 2}],
                 57600 - (4 - math.pi) * 2**2 * 12, id="vertical-fillet"),
    pytest.param([_PLATE, {"op": "chamfer", "name": "Bevel", "edge_selector": "top", "distance": 1}],
                 57600 - (80 + 60 - 4 / 3), id="top-chamfer"),
    pytest.param([_PLATE, {"op": "shell", "name": "Cavity", "thickness": 2}],
                 57600 - 76 * 56 * 10, id="shell"),
    pytest.param([{**_PLATE, "profile": {"kind": "rectangle", "width": 40, "height": 60, "center_y": -30}},
                  {"op": "mirror", "name": "Reflect", "plane": "yz"}], 57600, id="mirror"),
    pytest.param([_PLATE, _BOSS, {"op": "circ_pattern", "name": "Radial", "seed": "Boss",
                                  "axis": "z", "count": 6}], _PATTERN_MM3, id="circular-pattern"),
    pytest.param([_PLATE, _BOSS, {"op": "rect_pattern", "name": "Grid", "seed": "Boss",
                                  "count": 3, "count_y": 2, "spacing": 12, "spacing_y": 20}],
                 _PATTERN_MM3, id="rectangular-pattern"),
    pytest.param([_PLATE, {"op": "hole", "name": "Drill", "through_all": True,
                           "profile": {"kind": "circle", "diameter": 6, "center_x": 10}},
                  {"op": "circ_pattern", "name": "Radial", "seed": "Drill", "axis": "z", "count": 6}],
                 57600 - 6 * math.pi * 3**2 * 12, id="native-cut-pattern"),
])
def test_native_details(scene, steps, mm3):
    _build(scene, steps, mm3)
