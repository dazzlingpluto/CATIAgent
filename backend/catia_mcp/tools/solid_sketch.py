"""Sketch construction and explicit CATIA dimension bindings for solid builds."""
from __future__ import annotations

import math
from typing import Any

from pycatia.enumeration.enums import CatConstraintType

from backend.engineering.schemas import REVOLVE_OPS, ProfileSpec, SolidBuildSpec, SolidStep


def _short_name(part: Any, param: Any) -> str:
    return str(param.name).removeprefix(f"{part.name}\\")


class DimensionBindings:
    """One user parameter can drive many sketch constraints or feature limits."""

    def __init__(self, part: Any, spec: SolidBuildSpec):
        self.part = part
        self.specs = {p.name: p for p in spec.parameters}
        self.parameters: dict[str, Any] = {}
        self.entries: list[dict[str, Any]] = []
        self._array_depths: dict[str, Any] = {}
        self._formula_count = 0

    def bind(self, name: str, target: Any, value: float, *, radius: bool = False) -> None:
        spec = self.specs.get(name)
        if not spec:
            raise ValueError(f"参数 {name!r} 未在 parameters 中定义")
        if spec.unit.strip().lower() not in ("mm", "毫米") or not math.isclose(value, float(spec.value), abs_tol=1e-6):
            raise ValueError(f"参数 {name} 与几何尺寸 {value:g} mm 不一致")
        if name not in self.parameters:
            param = self.part.parameters.create_dimension(name, "LENGTH", value)
            self.parameters[name] = param
            self.entries.append({
                "semantic_name": name, "display_name": spec.display_name,
                "catia_name": _short_name(self.part, param), "value_type": "float",
                "unit": "mm", "default_value": value,
                "min_val": float(spec.min_val), "max_val": float(spec.max_val),
                "editable": True, "aliases": spec.aliases or [spec.display_name, name],
            })
        self._link(name, target, self.parameters[name], radius)

    def _link(self, name: str, target: Any, source: Any, radius: bool = False) -> None:
        expr = self.part.parameters.get_name_to_use_in_relation(source)
        if radius:
            expr = f"({expr}) / 2"
        self._formula_count += 1
        self.part.relations.create_formula(f"Formula_{name}_{self._formula_count}", "", target, expr)

    def limit(self, step: SolidStep, feature: Any) -> None:
        dim = feature.first_limit.dimension
        value = float(step.height_or_depth)
        if step.param_name:
            self.bind(step.param_name, dim, value)
            return
        pad = step.op in ("pad", "rib")
        name = str(feature.name)
        if not pad and step.profile.kind in ("circular_holes", "linear_holes"):
            # A legacy blind array has one editable depth, even though every
            # cutter is now rebuilt separately to detect missed holes.
            name = step.name
            if name in self._array_depths:
                self._link("Hole_Depth", dim, self._array_depths[name])
                return
            self._array_depths[name] = dim
        display = name + ("高度" if pad else "深度")
        self.entries.append({
            "semantic_name": name + ("_Height" if pad else "_Depth"),
            "display_name": display, "catia_name": _short_name(self.part, dim),
            "value_type": "float", "unit": "mm", "default_value": value,
            "min_val": 1.5 if pad else 1.0, "max_val": max(100.0, value * (3 if pad else 2)),
            "editable": True, "aliases": [display, "高度", "厚度"] if pad else [display, "深度"],
        })


def expand_holes(prof: ProfileSpec) -> list[ProfileSpec]:
    """One cutter per hole so a successful neighbour cannot hide a missed cut."""
    if prof.kind not in ("circular_holes", "linear_holes"):
        return [prof]
    count = int(prof.hole_count or 0)
    diameter = float(prof.hole_diameter or 0)
    if not (1 <= count <= 24) or diameter <= 0:
        raise ValueError("孔阵列需要 1~24 个孔和正孔径")
    if set(prof.param_bindings) - {"hole_diameter"}:
        raise ValueError("孔阵列仅支持绑定 hole_diameter")
    bindings = {"diameter": prof.param_bindings["hole_diameter"]} if prof.param_bindings else {}
    holes = []
    for i in range(count):
        if prof.kind == "circular_holes":
            r = float(prof.bolt_circle_diameter or 0) / 2
            if r <= 0:
                raise ValueError("分度圆直径必须为正")
            a = math.radians(prof.start_angle_deg) + math.tau * i / count
            dx, dy = r * math.cos(a), r * math.sin(a)
        else:
            spacing = prof.spacing if prof.spacing is not None else 1.5 * diameter
            dx, dy = (i - (count - 1) / 2) * spacing, 0.0
        holes.append(ProfileSpec(
            kind="circle", diameter=diameter, center_x=prof.center_x + dx,
            center_y=prof.center_y + dy, param_bindings=bindings,
        ))
    return holes


def _polygon(f2d: Any, points: list[tuple[float, float]]) -> None:
    if points and points[0] == points[-1]:
        points = points[:-1]
    if len(points) < 3:
        raise ValueError("封闭折线至少需要 3 个顶点")
    for a, b in zip(points, points[1:] + points[:1]):
        if a == b:
            raise ValueError("折线含重复相邻点")
        f2d.create_line(*a, *b)


def draw_profile(
    sketch: Any, step: SolidStep, prof: ProfileSpec, bindings: DimensionBindings,
) -> None:
    f2d = sketch.open_edition()
    radii = []
    try:
        cx, cy = prof.center_x, prof.center_y
        kind = prof.kind
        circles = {"circle": ("diameter",), "ring": ("outer_diameter", "inner_diameter")}
        if set(prof.param_bindings) - set(circles.get(kind, ())):
            raise ValueError(f"{kind} 轮廓的 param_bindings 包含不支持的尺寸")
        if kind in circles:
            for key in circles[kind]:
                diameter = float(getattr(prof, key) or 0)
                if diameter <= 0:
                    raise ValueError(f"{key} 必须为正")
                circle = f2d.create_closed_circle(cx, cy, diameter / 2)
                if key in prof.param_bindings:
                    ref = bindings.part.create_reference_from_object(circle)
                    constraint = sketch.constraints.add_mono_elt_cst(int(CatConstraintType.catCstTypeRadius), ref)
                    radii.append((prof.param_bindings[key], constraint.dimension, diameter))
        elif kind in ("rectangle", "centered_rectangle", "slot"):
            w, h = float(prof.width or 0), float(prof.height or 0)
            if min(w, h) <= 0:
                raise ValueError(f"{kind} 需要正的宽度和高度")
            if kind == "slot":
                if w <= h:
                    raise ValueError("长圆槽宽度必须大于高度")
                r = h / 2
                x1, x2 = cx - (w - h) / 2, cx + (w - h) / 2
                f2d.create_line(x1, cy + r, x2, cy + r)
                f2d.create_line(x2, cy - r, x1, cy - r)
                f2d.create_circle(x2, cy, r, 1.5 * math.pi, 2.5 * math.pi)
                f2d.create_circle(x1, cy, r, 0.5 * math.pi, 1.5 * math.pi)
            else:
                if kind == "centered_rectangle":
                    cx, cy = cx - w / 2, cy - h / 2
                _polygon(f2d, [(cx, cy), (cx + w, cy), (cx + w, cy + h), (cx, cy + h)])
        elif kind == "polygon":
            n = prof.sides
            r = float(prof.diameter or 0) / 2
            if n < 3 or r <= 0:
                raise ValueError("正多边形需要至少 3 条边和正外接圆直径")
            _polygon(f2d, [
                (cx + r * math.cos(math.tau * i / n), cy + r * math.sin(math.tau * i / n))
                for i in range(n)
            ])
        elif kind == "polyline":
            _polygon(f2d, [(x, y) for x, y in prof.points])
        else:
            raise ValueError(f"不支持的轮廓 {kind}")
        if step.op in REVOLVE_OPS:
            axis = (-200.0, 0.0, 200.0, 0.0) if step.revolve_axis == "x" else (0.0, -200.0, 0.0, 200.0)
            # PyCatia's Sketch.center_line setter forwards its argument as-is.
            # CATIA expects IDispatch here, not the Line2D Python wrapper.
            line = f2d.create_line(*axis)
            line.construction = True
            sketch.com_object.CenterLine = line.com_object
    finally:
        sketch.close_edition()
    for name, target, diameter in radii:
        bindings.bind(name, target, diameter, radius=True)
