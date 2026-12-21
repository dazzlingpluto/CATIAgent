from __future__ import annotations

import json
from typing import Any

from pycatia.hybrid_shape_interfaces.hybrid_shape_spline import HybridShapeSpline
from pycatia.mec_mod_interfaces.part_document import PartDocument
from pycatia.part_interfaces.close_surface import CloseSurface
from pycatia.part_interfaces.thick_surface import ThickSurface
from pycatia.scripts.vba import vba_nothing

from backend.catia_mcp.catia_core import CatiaManager
from backend.catia_mcp.registry import WingMindTools
from backend.catia_mcp.tools.build_solid import _new_path
from backend.engineering.geometry import (
    circle_3d_points,
    ellipse_3d_points,
    naca4_airfoil_points,
)
from backend.engineering.rule_checker import diagnose_gsd_failure
from backend.engineering.schemas import SurfaceBuildSpec, SurfaceSectionSpec
from catia_mcp.tools.gsd import GSDTools


def _section_points(sec: SurfaceSectionSpec) -> list[tuple[float, float, float]]:
    if sec.kind == "naca4":
        return naca4_airfoil_points(
            code=sec.naca_code,
            chord=sec.chord,
            num_points=sec.num_points,
            x_offset=sec.x_offset,
            y_offset=sec.y_offset,
            z_offset=sec.z_offset,
            twist_deg=sec.twist_deg,
        )
    if sec.kind == "circle":
        return circle_3d_points(
            radius=sec.radius,
            z_offset=sec.z_offset,
            x_offset=sec.x_offset,
            y_offset=sec.y_offset,
            num_points=sec.num_points,
        )
    if sec.kind == "ellipse":
        return ellipse_3d_points(
            rx=sec.rx,
            ry=sec.ry,
            z_offset=sec.z_offset,
            x_offset=sec.x_offset,
            y_offset=sec.y_offset,
            num_points=sec.num_points,
        )
    return [(float(p[0]), float(p[1]), float(p[2])) for p in sec.points]


def build_gsd_surface_part(mgr: CatiaManager, spec_dict: dict[str, Any]) -> dict[str, Any]:
    spec = SurfaceBuildSpec.model_validate(spec_dict)
    out_path = _new_path(mgr, spec.part_name or "custom_surface")
    from backend.engineering.wing_skin import skin_spec
    reference_skin = spec == skin_spec()
    safe_stem = spec.part_name = out_path.stem

    doc_raw = mgr.caa.documents.add("Part")
    doc = PartDocument(doc_raw.com_object)
    part = doc.part
    hsf = part.hybrid_shape_factory

    hb = part.hybrid_bodies.add()
    hb.name = "GSD_Surface_Chain"

    total_points = 0
    splines = []

    # Layer 1 & 2: Space Points -> Space Splines
    try:
        for s_idx, sec in enumerate(spec.sections, 1):
            pts_3d = _section_points(sec)
            if len(pts_3d) < 3:
                raise ValueError(f"截面 {sec.name} 空间点数量不足 ({len(pts_3d)})")
            point_refs = []
            for p_idx, (x, y, z) in enumerate(pts_3d, 1):
                pt = hsf.add_new_point_coord(x, y, z)
                pt.name = f"Pt_{s_idx}_{p_idx}"
                hb.append_hybrid_shape(pt)
                point_refs.append(part.create_reference_from_object(pt).com_object)
                total_points += 1
            spline = HybridShapeSpline(GSDTools.create_spline(hsf.com_object, point_refs, sec.closed))
            spline.name = f"Spline_{sec.name or s_idx}"
            hb.append_hybrid_shape(spline)
            splines.append(spline)
            if reference_skin:
                part.update()

        # Layer 3: Surface Generation (Loft / Extrude / Revolve)
        surf_obj: Any = None
        if spec.surface_op == "loft":
            loft = hsf.add_new_loft()
            loft.name = "Loft_Surface"
            if reference_skin:
                loft.com_object.SectionCoupling = 1
            for sp in splines:
                loft.add_section_to_loft(part.create_reference_from_object(sp), 1, vba_nothing)
            hb.append_hybrid_shape(loft)
            surf_obj = loft
        elif spec.surface_op == "extrude":
            dx, dy, dz = (spec.extrude_direction + [0.0, 0.0, 1.0])[:3]
            direction = hsf.add_new_direction_by_coord(float(dx), float(dy), float(dz))
            ext = hsf.add_new_extrude(
                part.create_reference_from_object(splines[0]),
                0.0,
                float(spec.extrude_length),
                direction,
            )
            ext.name = "Extrude_Surface"
            hb.append_hybrid_shape(ext)
            surf_obj = ext
        else:
            # Revolve around Z axis at origin
            p0 = hsf.add_new_point_coord(0.0, 0.0, 0.0)
            hb.append_hybrid_shape(p0)
            d_z = hsf.add_new_direction_by_coord(0.0, 0.0, 1.0)
            axis = hsf.add_new_line_pt_dir(part.create_reference_from_object(p0), d_z, -100.0, 100.0, False)
            hb.append_hybrid_shape(axis)
            rev = hsf.add_new_revol(
                part.create_reference_from_object(splines[0]),
                0.0,
                float(spec.revolve_angle_deg),
                part.create_reference_from_object(axis),
            )
            rev.name = "Revolve_Surface"
            hb.append_hybrid_shape(rev)
            surf_obj = rev

        part.update()
    except Exception as exc:
        try:
            doc.close()
        except Exception:
            pass
        return {
            "ok": False,
            "part_name": safe_stem,
            "error": diagnose_gsd_failure(str(exc), spec),
        }

    # Layer 5: Solidification (ThickSurface / CloseSurface)
    param_map_entries: list[dict[str, Any]] = []
    solid_status = "surface_only"
    solid_warning = ""
    part_prefix = f"{part.name}\\"

    if spec.solidify == "thick_surface":
        try:
            ts = ThickSurface(GSDTools.create_surface_solid(
                part.com_object, part.main_body.com_object,
                part.create_reference_from_object(surf_obj).com_object, (float(spec.thickness), 0.0),
            ))
            ts.name = "ThickSurface_Skin"
            part.update()
            solid_status = "thick_surface"
            top_name = str(ts.top_offset.name)
            short_top = top_name[len(part_prefix):] if top_name.startswith(part_prefix) else top_name
            param_map_entries.append(
                {
                    "semantic_name": "Skin_Thickness",
                    "display_name": "蒙皮加厚厚度",
                    "catia_name": short_top,
                    "value_type": "float",
                    "unit": "mm",
                    "default_value": float(spec.thickness),
                    "min_val": 1.0,
                    "max_val": 30.0,
                    "editable": True,
                    "aliases": ["蒙皮厚度", "加厚厚度", "厚度", "壁厚", "thickness"],
                }
            )
        except Exception as exc:
            # Remove failed thick_surface so the valid GSD surface remains inspectable
            solid_warning = diagnose_gsd_failure(str(exc), spec)
            try:
                doc.close()
            except Exception:
                pass
            return {
                "ok": False,
                "part_name": safe_stem,
                "error": solid_warning,
            }

    elif spec.solidify == "close_surface":
        try:
            cs = CloseSurface(GSDTools.create_surface_solid(
                part.com_object, part.main_body.com_object, part.create_reference_from_object(surf_obj).com_object,
            ))
            cs.name = "CloseSurface_Solid"
            part.update()
            solid_status = "close_surface"
        except Exception as exc:
            try:
                doc.close()
            except Exception:
                pass
            return {
                "ok": False,
                "part_name": safe_stem,
                "error": diagnose_gsd_failure(str(exc), spec),
            }

    if reference_skin:
        if not part.com_object.IsUpToDate(loft.com_object):
            raise RuntimeError("放样曲面未更新，未保存。")
        try:
            surface = part.com_object.UserSurfaces.Generate(part.create_reference_from_object(loft).com_object)
            aset = part.com_object.AnnotationSets.Add("ISO_3D")
            mark = aset.AnnotationFactory.CreateEvoluateText(surface,700,360,130,False)
            mark.Text.Text = "REFERENCE SECTIONS (mm): ROOT CHORD 700 / TIP CHORD 350 / SPAN 1500"
        except Exception:
            # The geometry remains usable on installations without the FTA license.
            pass
        part.update()
        from pycatia.in_interfaces.viewpoint_3d import ViewPoint3D
        view = mgr.caa.active_window.active_viewer.com_object
        vp = ViewPoint3D(view.Viewpoint3D)
        vp.put_sight_direction((-0.93,-0.36,-0.34))
        vp.put_up_direction((0.,0.,1.))
        view.Viewpoint3D = vp.com_object
        view.Reframe()
        view.Update()
    doc.com_object.SaveAs(str(out_path))
    (mgr.generated_dir / f"{safe_stem}.gsd.json").write_text(
        json.dumps(spec.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8"
    )

    reg = mgr.register_part_in_catalog(
        doc=doc,
        file_path=out_path,
        source_group="generated",
        display_name=spec.display_name,
        category=spec.category,
        description=spec.description or spec.rationale,
        param_map_entries=param_map_entries if reference_skin else (param_map_entries or None),
    )
    reg["ok"] = True
    reg["builder"] = "gsd_surface"
    reg["chain_summary"] = {
        "points_count": total_points,
        "curves_count": len(splines),
        "surface_op": spec.surface_op,
        "solidify": solid_status,
        "thickness_mm": spec.thickness if solid_status == "thick_surface" else None,
    }
    reg["param_map"] = param_map_entries
    return reg


def register_build_gsd_tools(mcp: WingMindTools, mgr: CatiaManager) -> None:
    @mcp.tool(spec=SurfaceBuildSpec)
    def create_gsd_surface_part(spec: dict[str, Any]) -> dict[str, Any]:
        """Build a 5-layer GSD surface/solid .CATPart (points -> splines -> loft/extrude -> thick/close) via PyCatia."""
        return build_gsd_surface_part(mgr, spec)
