from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from pycatia.enumeration.enums import CatLimitMode, CatMeasurableName
from pycatia.mec_mod_interfaces.part_document import PartDocument
from pycatia.part_interfaces.groove import Groove
from pycatia.part_interfaces.pad import Pad
from pycatia.part_interfaces.pocket import Pocket
from pycatia.part_interfaces.shaft import Shaft

from catia_mcp.tools.part_design import PartDesignTools
from backend.catia_mcp.catia_core import CatiaManager
from backend.catia_mcp.registry import WingMindTools
from backend.catia_mcp.tools.solid_details import apply_detail, resolve_face
from backend.catia_mcp.tools.solid_sketch import DimensionBindings, draw_profile, expand_holes
from backend.engineering.schemas import CUT_OPS, DETAIL_OPS, REVOLVE_OPS, SolidBuildSpec, SolidStep
from backend.engineering.solid_review import review_solid

_ADDITIONS = {"pad", "rib", "shaft"}
_DIRECTIONS = {"positive": 0, "negative": 1}


def _new_path(mgr: CatiaManager, name: str) -> Path:
    """A new build must not close or overwrite an existing document or baseline."""
    stem = "".join(c if c.isalnum() or c in "_-" else "_" for c in name).strip("_") or "custom_part"
    occupied = {p.stem.casefold() for p in mgr.list_part_files()}
    index = 1
    while True:
        base = stem if index == 1 else f"{stem}_{index}"
        index += 1
        candidate = mgr.generated_dir / f"{base}.CATPart"
        if candidate.is_reserved():
            continue
        path = mgr.assert_workspace_path(candidate)
        if (
            base.casefold() not in occupied
            and not path.exists()
            and not path.with_suffix(".CATProduct").exists()
            and not path.with_suffix(".build.json").exists()
            and not path.with_suffix(".gsd.json").exists()
            and not (mgr.previews_dir / f"{base}.top.png").exists()
            and not (mgr.versions_dir / base).exists()
            and not (mgr.param_map_dir / f"{base}.yaml").exists()
            and not (mgr.previews_dir / f"{base}.png").exists()
            and not mgr.find_open_document(path)
        ):
            return path


def _support(
    doc: PartDocument, part: Any, body: Any, planes: Any, step: SolidStep, bindings: DimensionBindings,
) -> Any:
    if step.face_index is not None:
        ref = resolve_face(doc, part, body, step.face_index)
        if doc.spa_workbench().get_measurable(ref).geometry_name != CatMeasurableName.CatMeasurablePlane:
            raise ValueError(f"第 {step.face_index} 个面不是平面，无法创建草图")
        return ref
    ref = part.create_reference_from_object(getattr(part.origin_elements, f"plane_{step.plane}"))
    if not step.plane_offset:
        return ref
    factory = part.hybrid_shape_factory
    offset = factory.add_new_plane_offset(ref, abs(step.plane_offset), step.plane_offset < 0)
    planes.append_hybrid_shape(offset)
    if step.plane_offset_param:
        bindings.bind(step.plane_offset_param, offset.offset, step.plane_offset)
    part.update_object(offset)
    ref = part.create_reference_from_object(offset)
    factory.gsm_visibility(ref, 0)
    return ref


def _rebuild(mgr: CatiaManager, doc: PartDocument, part: Any, op: str, before: float) -> float:
    part.update()
    # Product.Analyze gives mm³ without the display rounding of the catalog.
    try:
        after = float(doc.product.analyze.volume) / 1000.0
    except Exception:
        after = 0.0
    if after <= 0:
        after = float(mgr.measure_part(doc)["volume_cm3"])
    if not math.isfinite(after) or after <= 0:
        raise ValueError("重建后未测得有效实体体积")
    delta = after - before
    if math.isclose(before, after, rel_tol=1e-11, abs_tol=1e-8):
        raise ValueError(f"体积未变化（{before:g} cm³），请检查轮廓、支撑面和方向")
    if op in CUT_OPS and delta > 0:
        raise ValueError(f"切削后体积反而增加 {delta:g} cm³")
    if op in _ADDITIONS and delta < 0:
        raise ValueError(f"加料后体积反而减少 {-delta:g} cm³")
    return after


def _cut(
    mgr: CatiaManager, doc: PartDocument, part: Any, step: SolidStep, feature: Any, before: float,
) -> tuple[float, dict[str, Any]]:
    # On XY at z=0 the stock normally extends towards +Z. A top face usually
    # needs the opposite direction. Only 'auto' may reverse a rejected cut.
    if step.direction == "auto":
        initial = int(feature.direction_orientation) if step.face_index else int(step.plane_offset > 0)
        directions = (initial, 1 - initial)
    else:
        directions = (_DIRECTIONS[step.direction],)
    failures = []
    for orientation in directions:
        direction = "positive" if orientation == 0 else "negative"
        try:
            feature.direction_orientation = orientation
            if step.through_all:
                feature.first_limit.limit_mode = int(CatLimitMode.catUpToLastLimit)
            after = _rebuild(mgr, doc, part, step.op, before)
            return after, {
                "direction": direction, "direction_corrected": bool(failures),
                "through_all": step.through_all,
                "depth": None if step.through_all else step.height_or_depth,
            }
        except Exception as exc:
            failures.append(f"{direction}: {exc}")
    raise ValueError("未完成有效切削，请检查轮廓是否与材料相交。 " + " / ".join(failures))


def _measurements(before: float, after: float) -> dict[str, float]:
    return {
        "volume_before_cm3": round(before, 8),
        "volume_after_cm3": round(after, 8),
        "volume_delta_cm3": round(after - before, 8),
    }


def _check_pattern(
    prior: list[SolidStep], step: SolidStep, history: list[dict[str, Any]], delta: float,
) -> None:
    """Check native arrays without assuming constant thickness on a stepped blank."""
    seed_index = max(i for i, s in enumerate(prior) if s.name == step.seed)
    seed = prior[seed_index]
    seed_delta = history[seed_index]["volume_delta_cm3"]
    if delta * seed_delta <= 0:
        raise ValueError("阵列体积变化与种子特征方向不符")
    if len(prior) != 2 or seed_index != 1:
        return
    blank = prior[0]
    if (
        blank.op != "pad" or blank.plane != seed.plane or seed.face_index
        or seed.op not in ("pocket", "hole") or seed.profile.kind != "circle"
    ):
        return
    # Every full hole made parallel to the seed in a single prismatic blank
    # must remove the same volume. A smaller delta flags missed/overlapping holes.
    if step.op == "rect_pattern":
        if step.plane != seed.plane:
            return
        copies = step.count * step.count_y - 1
    else:
        if step.axis in seed.plane:
            return
        copies = step.count - 1
    expected = copies * seed_delta
    if not math.isclose(expected, delta, rel_tol=1e-5, abs_tol=1e-6):
        raise ValueError(
            f"阵列应新增 {copies} 个同等切削量的孔，预计去除 {-expected:.6g} cm³，"
            f"实测 {-delta:.6g} cm³，请检查孔是否越界或重叠"
        )


def _sketch_feature(
    mgr: CatiaManager, doc: PartDocument, part: Any, step: SolidStep, sketch: Any,
    name: str, bindings: DimensionBindings, before: float,
) -> tuple[Any, float, dict[str, Any]]:
    # Native PartDesignTools constructors operate on this exact part and
    # sketch. Never resolve ActiveDocument or start another COM connection.
    native_part, native_sketch = part.com_object, sketch.com_object
    body = part.main_body.com_object
    if step.op in REVOLVE_OPS:
        raw = PartDesignTools.create_revolution(
            native_part, native_sketch, float(step.angle_deg), body=body,
            cut=step.op == "groove", use_center_line=True,
        )
        feature = Groove(raw) if step.op == "groove" else Shaft(raw)
        feature.name = name
        info = {"angle_deg": step.angle_deg, "revolve_axis": step.revolve_axis}
    elif step.op in ("pocket", "hole"):
        # WingMind holes have a circle (including diameter formulas), not a
        # point sketch. The shared pocket constructor keeps those constraints.
        # Through pockets switch to the native "up to last" limit in _cut.
        feature = Pocket(PartDesignTools.create_pocket(
            native_part, native_sketch, 1.0 if step.through_all else float(step.height_or_depth),
            body=body, orientation=_DIRECTIONS.get(step.direction),
        ))
        feature.name = name
        if not step.through_all:
            bindings.limit(step, feature)
        after, info = _cut(mgr, doc, part, step, feature, before)
        return feature, after, info
    elif step.op in ("pad", "rib"):
        feature = Pad(PartDesignTools.create_pad(
            native_part, native_sketch, float(step.height_or_depth),
            body=body, orientation=_DIRECTIONS.get(step.direction),
        ))
        feature.name = name
        bindings.limit(step, feature)
        info = {"height": step.height_or_depth}
    else:
        raise ValueError(f"未实现的草图特征 {step.op}")
    return feature, _rebuild(mgr, doc, part, step.op, before), info


def _feature_name(base: str, used: set[str], reserved: set[str]) -> str:
    name, suffix = base, 1
    while name.casefold() in used or name.casefold() in reserved:
        suffix += 1
        name = f"{base}_{suffix}"
    used.add(name.casefold())
    return name


def build_solid_geometry(mgr: CatiaManager, doc: PartDocument, spec: SolidBuildSpec) -> dict[str, Any]:
    """Build in an empty, caller-owned CATPart. No disk or catalog side effects."""
    if not spec.steps:
        raise ValueError("实体建模至少需要一个特征")
    part = doc.part
    body = part.main_body
    planes = None
    if any(step.plane_offset for step in spec.steps):
        planes = part.hybrid_bodies.add()
        planes.name = "Construction_Planes"

    bindings = DimensionBindings(part, spec)
    features: dict[str, Any] = {}
    step_names = {s.name.casefold() for s in spec.steps}
    used_names: set[str] = set()
    created = []
    volume = 0.0
    for idx, raw_step in enumerate(spec.steps, 1):
        step = raw_step
        if raw_step.name.casefold() in used_names:
            name = _feature_name(raw_step.name, used_names, step_names)
            step = raw_step.model_copy(update={"name": name})
        else:
            used_names.add(step.name.casefold())
        label = f"第 {idx} 步 {step.name} ({step.op})"
        before = volume
        info: dict[str, Any] = {}
        try:
            if step.op in DETAIL_OPS:
                feature = apply_detail(doc, part, body, step, features)
                volume = _rebuild(mgr, doc, part, step.op, before)
                if step.op in ("rect_pattern", "circ_pattern"):
                    _check_pattern(spec.steps[:idx - 1], step, created, volume - before)
                features[raw_step.name] = feature
            else:
                support = _support(doc, part, body, planes, step, bindings)
                profiles = expand_holes(step.profile)
                individual = []
                for j, prof in enumerate(profiles, 1):
                    name = step.name
                    if len(profiles) > 1:
                        name = _feature_name(f"{step.name}_{j:02d}", used_names, step_names)
                        label = f"第 {idx} 步 {step.name} ({step.op}) 第 {j}/{len(profiles)} 孔"
                    part.in_work_object = body
                    sketch = body.sketches.add(support)
                    sketch.name = f"Sketch_{name}_{idx}"
                    draw_profile(sketch, step, prof, bindings)
                    previous = volume
                    feature, volume, info = _sketch_feature(
                        mgr, doc, part, step, sketch, name, bindings, previous,
                    )
                    if len(profiles) > 1:
                        individual.append({"name": name, **info, **_measurements(previous, volume)})
                    else:
                        features[raw_step.name] = feature
                if individual:
                    info = {
                        "hole_count": len(individual), "holes": individual,
                        "through_all": step.through_all,
                        "direction_corrected": any(h.get("direction_corrected") for h in individual),
                    }
            created.append({"op": step.op, "name": step.name, **info, **_measurements(before, volume)})
        except Exception as exc:
            raise ValueError(f"{label} 失败，{exc}") from exc

    # Keep construction planes out of the new part's shaded and inspection views.
    if hasattr(doc, "com_object") and hasattr(part, "origin_elements"):
        selection = doc.com_object.Selection
        try:
            selection.Clear()
            for key in ("xy", "yz", "zx"):
                selection.Add(getattr(part.origin_elements, "plane_" + key).com_object)
            selection.VisProperties.SetShow(1)
        finally:
            selection.Clear()

    return {
        "features_created": created, "param_map": bindings.entries,
        "unbound_parameters": [p.name for p in spec.parameters if p.name not in bindings.parameters],
    }


def build_solid_part(mgr: CatiaManager, spec_dict: dict[str, Any]) -> dict[str, Any]:
    doc = None
    name = str(spec_dict.get("part_name", "custom_part"))
    stage = "方案校验"
    try:
        spec = SolidBuildSpec.model_validate(spec_dict)
        if spec.components:
            raise ValueError("包含 components 的方案请使用 create_solid_assembly")
        review = review_solid(spec)
        if not review.passed:
            return {
                "ok": False, "part_name": spec.part_name, "retryable": False,
                "error": "实体方案预审失败，" + " / ".join(i.message for i in review.issues),
                "review": review.model_dump(),
            }
        stage = "新建文件"
        path = _new_path(mgr, spec.part_name)
        name = spec.part_name = path.stem
        doc = mgr.caa.documents.add("Part")
        doc = PartDocument(doc.com_object)
        stage = "实体重建"
        result = build_solid_geometry(mgr, doc, spec)
        stage = "保存"
        if path.exists():
            raise FileExistsError(f"同名文件已存在，已停止保存 {path.name}")
        doc.com_object.SaveAs(str(path))
        if not path.is_file() or not path.stat().st_size:
            raise OSError(f"CATIA 未生成有效文件 {path.name}")
        with path.with_suffix(".build.json").open("x", encoding="utf-8") as output:
            output.write(spec.model_dump_json(indent=2))
        stage = "归档"
        reg = mgr.register_part_in_catalog(
            doc=doc, file_path=path, source_group="generated", display_name=spec.display_name,
            category=spec.category, description=spec.description or spec.rationale,
            param_map_entries=result["param_map"] or None,
        )
        return {**reg, "ok": True, "builder": "solid", **result}
    except Exception as exc:
        error = f"CATIA {stage}失败，{exc}"
        if doc is not None:
            try:
                doc.close()
            except Exception as close_error:
                error += f"。新建文档未能关闭，{close_error}"
        return {"ok": False, "part_name": name, "error": error, "retryable": stage == "实体重建"}


def register_build_solid_tools(mcp: WingMindTools, mgr: CatiaManager) -> None:
    @mcp.tool(spec=SolidBuildSpec)
    def create_solid_part(spec: dict[str, Any]) -> dict[str, Any]:
        """Build a parametric 3D solid .CATPart from scratch and verify each feature."""
        return build_solid_part(mgr, spec)
