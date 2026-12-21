from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.agents.llm import DualLLMClient  # noqa: E402
from backend.engineering.geometry import naca4_airfoil_points  # noqa: E402
from backend.engineering.rule_checker import RuleChecker  # noqa: E402
from backend.engineering.schemas import (  # noqa: E402
    ProfileSpec,
    SolidBuildSpec,
    SolidStep,
    SurfaceBuildSpec,
    SurfaceSectionSpec,
)


def test_naca4_airfoil_points_geometry() -> None:
    pts = naca4_airfoil_points(code="2412", chord=300.0, num_points=21, x_offset=50.0, z_offset=600.0)
    assert len(pts) >= 15
    assert all(len(p) == 3 for p in pts)
    assert all(abs(p[2] - 600.0) < 1e-6 for p in pts)
    # No consecutive duplicate points (would break CATIA HybridShapeSpline)
    for a, b in zip(pts, pts[1:]):
        dist2 = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
        assert dist2 > 1e-4


def test_solid_spec_validation_pass_and_fail() -> None:
    checker = RuleChecker()
    good = SolidBuildSpec(
        part_name="test_flange",
        steps=[
            SolidStep(
                op="pad",
                name="Base",
                profile=ProfileSpec(kind="ring", outer_diameter=120.0, inner_diameter=40.0),
                height_or_depth=15.0,
            ),
            SolidStep(
                op="pocket",
                name="Holes",
                profile=ProfileSpec(kind="circular_holes", bolt_circle_diameter=85.0, hole_diameter=10.0, hole_count=6),
                through_all=True,
            ),
        ],
    )
    assert checker.check_solid_spec(good).passed is True

    bad_bolt = SolidBuildSpec(
        part_name="bad_flange",
        steps=[
            SolidStep(
                op="pad",
                name="Base",
                profile=ProfileSpec(kind="ring", outer_diameter=120.0, inner_diameter=40.0),
                height_or_depth=15.0,
            ),
            SolidStep(
                op="pocket",
                name="Holes",
                profile=ProfileSpec(kind="circular_holes", bolt_circle_diameter=115.0, hole_diameter=10.0, hole_count=6),
                through_all=True,
            ),
        ],
    )
    res = checker.check_solid_spec(bad_bolt)
    assert res.passed is False
    assert res.issues[0].rule_id == "BUILD-SOL-BOLT-02"


def test_surface_spec_validation_pass_and_fail() -> None:
    checker = RuleChecker()
    good = SurfaceBuildSpec(
        part_name="test_wing",
        surface_op="loft",
        sections=[
            SurfaceSectionSpec(name="Root", kind="naca4", naca_code="2412", chord=300.0, z_offset=0.0),
            SurfaceSectionSpec(name="Tip", kind="naca4", naca_code="2412", chord=180.0, z_offset=600.0),
        ],
        solidify="thick_surface",
        thickness=2.0,
    )
    assert checker.check_surface_spec(good).passed is True

    bad_thk = SurfaceBuildSpec(
        part_name="bad_wing",
        surface_op="loft",
        sections=[
            SurfaceSectionSpec(name="Root", kind="naca4", naca_code="2412", chord=300.0, z_offset=0.0),
            SurfaceSectionSpec(name="Tip", kind="naca4", naca_code="2412", chord=180.0, z_offset=600.0),
        ],
        solidify="thick_surface",
        thickness=0.3,
    )
    res = checker.check_surface_spec(bad_thk)
    assert res.passed is False
    assert res.issues[0].rule_id == "BUILD-GSD-THK"


def test_offline_llm_universal_routing_and_specs() -> None:
    llm = DualLLMClient(force_offline=True)
    r_solid = llm.route_intent(
        "新建一个法兰盘：外径 120 mm，厚 15 mm，中心孔 40 mm，分度圆 85 mm 均布 6 个直径 10 mm 螺栓孔",
        ["gear_rib"],
    )
    assert r_solid["intent"] == "create_solid"

    spec_solid = llm.generate_solid_spec(
        "新建一个法兰盘：外径 120 mm，厚 15 mm，中心孔 40 mm，分度圆 85 mm 均布 6 个直径 10 mm 螺栓孔"
    )
    assert spec_solid.steps[0].profile.outer_diameter == 120.0
    assert spec_solid.steps[1].profile.hole_count == 6

    r_surf = llm.route_intent(
        "用 NACA 2412 翼型生成一段根弦 300 mm、梢弦 180 mm、展长 600 mm、后掠 15 度的机翼蒙皮，加厚 2 mm",
        ["gear_rib"],
    )
    assert r_surf["intent"] == "create_surface"

    spec_surf = llm.generate_surface_spec(
        "用 NACA 2412 翼型生成一段根弦 300 mm、梢弦 180 mm、展长 600 mm、后掠 15 度的机翼蒙皮，加厚 2 mm"
    )
    assert spec_surf.sections[0].naca_code == "2412"
    assert spec_surf.sections[1].chord == 180.0
    assert spec_surf.sections[1].z_offset == 600.0
    assert spec_surf.thickness == 2.0

    # Follow-up pronoun resolution with active_part
    r_follow = llm.route_intent("把刚才生成零件的厚度改成 20 mm", ["gear_rib", "gen_flange_1"], active_part="gen_flange_1")
    assert r_follow["intent"] == "modify"
    assert r_follow["part"] == "gen_flange_1"
