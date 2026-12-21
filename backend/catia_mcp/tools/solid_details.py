"""CATIA Part Design details using the current, updated body as support.

Topology indices are one-based, in CATIA Selection.Search order for this step.
The caller owns the document and checks the rebuilt volume after each feature.
"""
from __future__ import annotations

import math
from typing import Any

from pycatia.enumeration.enums import (
    CatChamferMode,
    CatChamferOrientation,
    CatChamferPropagation,
    CatFilletEdgePropagation,
    CatMeasurableName,
)

from backend.engineering.schemas import SolidStep


_TOL = 1e-6


def _boundaries(doc: Any, part: Any, body: Any, kind: str) -> list[Any]:
    """Resolve references before changing the body. Never search the whole part."""
    part.update()
    selection = doc.selection
    failures = []
    for expression in (f"Topology.CGM{kind},sel", f"Topology.{kind},sel"):
        selection.clear()
        try:
            selection.add(body)
            try:
                selection.search(expression)
            except Exception as exc:
                failures.append(f"{expression} ({exc})")
                continue
            count = selection.count2
            if count:
                refs = [selection.item2(i).reference for i in range(1, count + 1)]
                if kind == "Edge":
                    # CGMEdge also returns hidden wireframe edges of consumed
                    # sketches. At the bottom plane they coincide with the
                    # solid and can make AddObjectToFillet fail on duplicate edges.
                    refs = [r for r in refs if not str(getattr(r, "display_name", "")).startswith(
                        ("Selection_Wire", "Selection_Border")
                    )]
                if refs:
                    return refs
            failures.append(f"{expression} (0)")
        finally:
            selection.clear()
    raise ValueError(f"当前实体没有可用的 {kind}，CATIA 检索结果为 {' / '.join(failures)}")


def _indexed(refs: list[Any], index: int, label: str) -> Any:
    if not 1 <= index <= len(refs):
        raise ValueError(f"{label}序号 {index} 超出当前实体范围 1~{len(refs)}")
    return refs[index - 1]


def resolve_face(doc: Any, part: Any, body: Any, face_index: int | None = None) -> Any:
    """Return an indexed face or the highest horizontal face (largest at a tie)."""
    faces = _boundaries(doc, part, body, "Face")
    if face_index is not None:
        return _indexed(faces, face_index, "面")
    spa = doc.spa_workbench()
    horizontal = []
    for face in faces:
        measure = spa.get_measurable(face)
        if measure.geometry_name != CatMeasurableName.CatMeasurablePlane:
            continue
        plane = measure.get_plane()  # origin, first and second in-plane unit vectors
        if abs(plane[5]) <= _TOL and abs(plane[8]) <= _TOL:
            horizontal.append((plane[2], measure.area, face))
    if not horizontal:
        raise ValueError("找不到水平开口面，请用 face_index 指定要移除的面")
    return max(horizontal, key=lambda entry: entry[:2])[2]


def _edges(doc: Any, part: Any, body: Any, step: SolidStep) -> list[Any]:
    refs = _boundaries(doc, part, body, "Edge")
    if step.edge_indices:
        if len(set(step.edge_indices)) != len(step.edge_indices):
            raise ValueError("edge_indices 包含重复边")
        return [_indexed(refs, i, "边") for i in step.edge_indices]
    selector = step.edge_selector
    if selector == "all":
        return refs
    if selector not in ("top", "bottom", "vertical"):
        raise ValueError(f"不支持的选边方式 {selector}")

    spa = doc.spa_workbench()
    samples = []
    for i, ref in enumerate(refs, 1):
        try:
            measure = spa.get_measurable(ref)
            kind = measure.geometry_name
            if selector == "vertical" and kind != CatMeasurableName.CatMeasurableLine:
                continue
            # The three points on a circle can all lie at the same Z even if
            # the plane is tilted. Use the axis to classify circular edges.
            if kind == CatMeasurableName.CatMeasurableCircle:
                axis = measure.get_axis()
                if math.hypot(axis[0], axis[1]) <= _TOL:
                    z = measure.get_center()[2]
                    samples.append((ref, (z, z, z), False))
                    continue
            xyz = measure.get_points_on_curve()
            vertical = (
                kind == CatMeasurableName.CatMeasurableLine
                and math.hypot(xyz[6] - xyz[0], xyz[7] - xyz[1]) <= _TOL
                and abs(xyz[8] - xyz[2]) > _TOL
            )
            # A tilted arc can contribute to the height range but cannot
            # itself be selected as a horizontal edge.
            samples.append((None if kind == CatMeasurableName.CatMeasurableCircle else ref, xyz[2::3], vertical))
        except Exception as exc:
            raise ValueError(f"边 {i} 的空间测量失败，无法按 {selector} 选边，可指定 edge_indices ({exc})") from exc
    if selector == "vertical":
        selected = [ref for ref, _, vertical in samples if vertical]
    else:
        extreme = max if selector == "top" else min
        target = extreme(z for _, zs, _ in samples for z in zs)
        selected = [ref for ref, zs, _ in samples if ref is not None and all(abs(z - target) <= _TOL for z in zs)]
    if not selected:
        raise ValueError(f"当前实体中没有符合 {selector} 的边，请指定 edge_indices")
    return selected


def _pattern_axes(part: Any, body: Any, name: str, axes: str) -> tuple[Any, list[Any]]:
    """Create oriented construction lines through (0,0,0), outside the solid."""
    factory = part.hybrid_shape_factory
    group = part.hybrid_bodies.add()
    group.name = f"{name}_Directions"

    def append(item: Any) -> Any:
        group.append_hybrid_shape(item)
        part.update_object(item)
        ref = part.create_reference_from_object(item)
        factory.gsm_visibility(ref, 0)
        return ref

    try:
        origin = append(factory.add_new_point_coord(0.0, 0.0, 0.0))
        lines = []
        for axis in axes:
            direction = factory.add_new_direction_by_coord(*(float(c == axis) for c in "xyz"))
            line = factory.add_new_line_pt_dir(origin, direction, 0.0, 100.0, False)
            lines.append(append(line))
        return origin, lines
    finally:
        part.in_work_object = body


def _pattern(part: Any, body: Any, step: SolidStep, features: dict[str, Any]) -> Any:
    if not step.seed or step.seed not in features:
        raise ValueError(f"阵列种子 {step.seed!r} 不可用，seed 必须引用先前的单个实体特征名")
    seed = features[step.seed]
    sf = part.shape_factory
    if step.op == "circ_pattern":
        if step.count < 2:
            raise ValueError("圆周阵列的 count 必须至少为 2（含种子）")
        center, (axis,) = _pattern_axes(part, body, step.name, step.axis)
        result = sf.add_new_circ_pattern(
            seed, 1, step.count, 1.0, 360.0 / step.count, 1, 1, center, axis, True, 0.0, True
        )
        result.radial_alignment = True
        return result
    if min(step.count, step.count_y) < 1 or step.count * step.count_y < 2:
        raise ValueError("矩形阵列须有至少 2 个实例（含种子），每向至少 1 个")
    if min(step.spacing, step.spacing_y) <= 0:
        raise ValueError("矩形阵列的 spacing 和 spacing_y 必须大于 0")
    _, (first, second) = _pattern_axes(part, body, step.name, step.plane)
    return sf.add_new_rect_pattern(
        seed, step.count, step.count_y, float(step.spacing), float(step.spacing_y),
        1, 1, first, second, True, True, 0.0,
    )


def apply_detail(doc: Any, part: Any, body: Any, step: SolidStep, features: dict[str, Any]) -> Any:
    """Create a native CATIA feature. Fail the step if any target is unavailable."""
    dimension = {"fillet": "radius", "chamfer": "distance", "shell": "thickness"}.get(step.op)
    if dimension and getattr(step, dimension) <= 0:
        raise ValueError(f"{step.op} 的 {dimension} 必须大于 0")
    part.in_work_object = body
    sf = part.shape_factory
    if step.op in ("fillet", "chamfer"):
        first, *others = _edges(doc, part, body, step)
        if step.op == "fillet":
            feature = sf.add_new_solid_edge_fillet_with_constant_radius(
                first, CatFilletEdgePropagation.catMinimalFilletEdgePropagation, float(step.radius)
            )
            for ref in others:
                feature.add_object_to_fillet(ref)
        else:
            feature = sf.add_new_chamfer(
                first, CatChamferPropagation.catMinimalChamfer, CatChamferMode.catTwoLengthChamfer,
                CatChamferOrientation.catNoReverseChamfer, float(step.distance), float(step.distance),
            )
            for ref in others:
                feature.add_element_to_chamfer(ref)
    elif step.op == "shell":
        face = resolve_face(doc, part, body, step.face_index)
        feature = sf.add_new_shell(face, float(step.thickness), 0.0)
    elif step.op in ("rect_pattern", "circ_pattern"):
        feature = _pattern(part, body, step, features)
    elif step.op == "mirror":
        if step.seed:
            raise ValueError("镜像作用于整个当前实体，不支持指定 seed")
        if step.plane_offset:
            raise ValueError("镜像仅支持原点基准面，请将 plane_offset 设为 0")
        plane = getattr(part.origin_elements, f"plane_{step.plane}")
        feature = sf.add_new_mirror(part.create_reference_from_object(plane))
    else:
        raise ValueError(f"未实现的实体细节特征 {step.op}")
    feature.name = step.name
    return feature
