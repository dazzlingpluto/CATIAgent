"""Checks that can be decided from a build plan, before a CATIA session exists."""
from __future__ import annotations

import math
from collections.abc import Iterable

from backend.engineering.schemas import (
    CUT_OPS, DETAIL_OPS, REVOLVE_OPS, ReviewIssue, ReviewResult, SolidBuildSpec, SolidPartSpec, SolidStep,
)

# All radial intervals below are in diameter units so they can be compared to PCD.
Interval = tuple[float, float]


def _union(intervals: Iterable[Interval]) -> list[Interval]:
    result: list[Interval] = []
    for left, right in sorted(intervals):
        if result and left <= result[-1][1]:
            result[-1] = result[-1][0], max(result[-1][1], right)
        elif right > left:
            result.append((left, right))
    return result


def _span(s: SolidStep) -> Interval:
    z, d = s.plane_offset, s.height_or_depth
    if s.through_all:
        d = math.inf
    if s.direction == "negative":
        return z - d, z
    if s.direction == "auto" and s.op in ("pocket", "hole"):
        # Leave direction resolution to the measured cut when either side can work.
        return z - d, z + d
    return z, z + d


def _revolution_radius_range(step: SolidStep) -> Interval | None:
    """Signed distances from the local revolution axis in sketch coordinates."""
    p = step.profile
    vertical = step.revolve_axis == "y"
    center = p.center_x if vertical else p.center_y
    if p.kind == "polyline" and p.points and all(len(point) == 2 for point in p.points):
        radii = [point[0 if vertical else 1] for point in p.points]
        return min(radii), max(radii)
    if p.kind in ("rectangle", "centered_rectangle", "slot"):
        span = (p.width if vertical else p.height) or 0.0
        if p.kind == "rectangle":
            return center, center + span
        return center - span / 2, center + span / 2
    if p.kind in ("circle", "ring"):
        radius = ((p.outer_diameter if p.kind == "ring" else p.diameter) or 0.0) / 2
        return center - radius, center + radius
    return None


def _radial_stock(previous: list[SolidStep], cut: SolidStep) -> list[Interval] | None:
    """Project contiguous material at the cut depth. Unknown shapes defer to CATIA.

    Each axial slice is evaluated separately, in build order. A later web can fill
    the rim's opening. A blind bore only removes stock at the depths it reaches.
    """
    cp = cut.profile
    if cut.face_index or cp.center_x or cp.center_y:
        return None
    z0, z1 = _span(cut)
    layers = []
    breaks = set()
    for s in previous:
        p = s.profile
        if s.op in DETAIL_OPS or s.op in REVOLVE_OPS or s.face_index or s.plane != cut.plane:
            return None
        if s.op in ("pocket", "hole") and (p.kind not in ("circle", "ring") or p.center_x or p.center_y):
            continue
        if p.kind not in ("circle", "ring") or p.center_x or p.center_y:
            return None
        a, b = _span(s)
        a, b = max(a, z0), min(b, z1)
        if b <= a:
            continue
        lo = p.inner_diameter or 0.0
        hi = (p.outer_diameter if p.kind == "ring" else p.diameter) or 0.0
        layers.append((a, b, lo, hi, s.op in ("pad", "rib")))
        breaks.update((a, b))
    zs = sorted(breaks)
    available = []
    for start, end in zip(zs, zs[1:]):
        material = []
        for a, b, lo, hi, add in layers:
            if start < a or end > b:
                continue
            if add:
                material = _union([*material, (lo, hi)])
            else:
                material = _union(
                    piece for l, r in material
                    for piece in ((l, min(lo, r)), (max(hi, l), r))
                )
        available.extend(material)
    return _union(available)


def review_solid(spec: SolidBuildSpec) -> ReviewResult:
    issues: list[ReviewIssue] = []
    total = 0

    def review_part(part: SolidPartSpec) -> None:
        nonlocal total
        prefix = f"{part.part_name}." if spec.components else ""
        seen: dict[str, SolidStep] = {}
        previous: list[SolidStep] = []
        params = {p.name: p for p in part.parameters}
        step = None

        def check(ok, code, field, current, allowed, message, suggestion=None):
            nonlocal total
            total += 1
            if ok:
                return
            path = prefix + (f"{step.name}." if step else "") + field
            issues.append(ReviewIssue(
                rule_id=f"BUILD-SOL-{code}", parameter=path, current=current,
                allowed=allowed, message=f"[{path}] {message}", suggestion=suggestion,
                user_explicit=bool(step and step.user_explicit),
            ))

        check(part.steps, "00", "steps", len(part.steps), "至少 1 步", "缺少实体特征。")
        if spec.components and part.color_rgb is not None:
            check(all(0 <= c <= 255 for c in part.color_rgb), "RGB", "color_rgb", part.color_rgb,
                  "0~255", "显示颜色各通道需在 0 到 255 之间。")
        check(len(params) == len(part.parameters), "PARAM", "parameters", len(params), "名称唯一", "参数重名。")
        for up in params.values():
            check(up.min_val <= up.value <= up.max_val, "PARAM", up.name, up.value,
                  f"[{up.min_val}, {up.max_val}]", "参数初值超出自身范围。")
        for step in part.steps:
            op = step.op
            p = step.profile
            cut = op in CUT_OPS
            check(step.name.strip() and (step.name == "Feature" or step.name not in seen),
                  "NAME", "name", step.name, "唯一名称", "特征名称为空或重复。")
            if not previous:
                check(op in ("pad", "shaft"), "BASE", "op", op, "pad / shaft", "请先创建基体。")
            if op in ("rect_pattern", "circ_pattern"):
                seed = seen.get(step.seed)
                check(seed and seed.op in ("pad", "pocket", "hole", "rib", "shaft", "groove") and
                      seed.profile.kind not in ("linear_holes", "circular_holes"),
                      "SEED", "seed", step.seed, "先前的单个特征", "找不到可阵列的种子。")
                check(step.count >= 2, "COUNT", "count", step.count, ">= 2", "阵列数量包含种子。")
                if op == "rect_pattern":
                    check(step.count_y >= 1 and step.spacing > 0 and step.spacing_y > 0,
                          "PITCH", "spacing", step.spacing, "> 0", "阵列间距和行数必须为正。")
            if op == "mirror":
                check(not step.seed and not step.plane_offset, "MIRROR", "plane", step.plane,
                      "原始基准面", "镜像作用于当前整体，请仅指定基准面。")
            if op in ("fillet", "chamfer", "shell"):
                field = {"fillet": "radius", "chamfer": "distance", "shell": "thickness"}[op]
                val = getattr(step, field)
                check(val > 0, "SIZE", field, val, "> 0", "修饰特征尺寸必须为正。")
                check(all(i > 0 for i in step.edge_indices), "EDGE", "edge_indices", step.edge_indices,
                      ">= 1", "边编号从 1 开始。")
            seen[step.name] = step
            if op in DETAIL_OPS:
                previous.append(step)
                continue
            if op in REVOLVE_OPS:
                check(0 < step.angle_deg <= 360, "ANGLE", "angle_deg", step.angle_deg,
                      "(0, 360]", "旋转角度应在 0 到 360 度之间。")
                radial = _revolution_radius_range(step)
                if radial is not None:
                    check(not radial[0] < 0 < radial[1] and any(radial),
                          "AXIS", "profile", radial, "转轴一侧", "旋转轮廓不能横跨转轴或全部落在转轴上。")
                if op == "groove":
                    check(p.kind not in ("linear_holes", "circular_holes"),
                          "GROOVE", "profile.kind", p.kind, "单个封闭截面", "旋转切槽不能用孔阵列作为截面。")
            elif not step.through_all:
                check(step.height_or_depth > 0, "01", "height_or_depth", step.height_or_depth,
                      "> 0 mm", "深度或高度必须为正。")
                if not cut:
                    check(step.height_or_depth >= 1.5, "THK", "height_or_depth", step.height_or_depth,
                          ">= 1.5 mm", "板厚或加强筋厚度低于 1.5 mm。", 2.0)
            if op == "hole":
                check(p.kind == "circle", "HOLE", "profile", p.kind, "circle", "单孔需要圆形轮廓。")
            if step.plane_offset_param:
                up = params.get(step.plane_offset_param)
                check(up is not None and step.plane_offset > 0 and
                      math.isclose(up.value, step.plane_offset, abs_tol=1e-6),
                      "OFFSET", "plane_offset_param", step.plane_offset_param,
                      "与正向偏移量一致的参数", "偏移平面参数与偏移值不一致。")
            if step.param_name:
                up = params.get(step.param_name)
                check(up is not None and not step.through_all and op not in REVOLVE_OPS and
                      math.isclose(step.height_or_depth, up.value, abs_tol=1e-6),
                      "BIND", "param_name", step.param_name, "与高度或深度一致的参数",
                      "param_name 只绑定高度或盲孔深度，孔径请用 profile.param_bindings。")
            bindable = {"ring": ("outer_diameter", "inner_diameter"), "circle": ("diameter",),
                        "circular_holes": ("hole_diameter",), "linear_holes": ("hole_diameter",)}
            for key, param in p.param_bindings.items():
                check(key in bindable.get(p.kind, ()) and param in params and getattr(p, key) is not None and
                      math.isclose(getattr(p, key), params[param].value, abs_tol=1e-6),
                      "BIND", key, param, "与直径初值一致的参数", "直径未正确绑定。")

            if p.kind == "ring":
                inner, outer = p.inner_diameter or 0, p.outer_diameter or 0
                check(0 < inner <= outer - 3, "RING", "inner_diameter", inner,
                      "环壁 >= 1.5 mm", "圆环直径无效或壁厚不足。")
            elif p.kind in ("circle", "polygon"):
                check((p.diameter or 0) > 0, "DIA", "diameter", p.diameter, "> 0", "请给出有效直径。")
                if p.kind == "polygon":
                    check(p.sides >= 3, "SIDES", "sides", p.sides, ">= 3", "多边形至少需要三条边。")
                if op in ("pocket", "hole") and p.kind == "circle" and p.diameter:
                    stock = _radial_stock(previous, step)
                    if stock is not None:
                        check(any(p.diameter < hi - 3 and p.diameter > lo for lo, hi in stock),
                              "HOLE", "diameter", p.diameter, "与材料相交并保留边距",
                              "中心孔未切入材料或外缘余量不足。")
            elif p.kind in ("rectangle", "centered_rectangle", "slot"):
                check((p.width or 0) >= 2 and (p.height or 0) >= 2, "RECT", "width/height",
                      [p.width, p.height], ">= 2 mm", "轮廓长宽必须至少为 2 mm。")
                if p.kind == "slot":
                    check((p.width or 0) > (p.height or 0), "SLOT", "width", p.width, "> height",
                          "长圆槽的宽度应大于高度。")
            elif p.kind == "polyline":
                check(len(p.points) >= 3 and all(len(x) == 2 for x in p.points), "POINTS", "points",
                      len(p.points), "至少 3 个二维点", "闭合轮廓需要至少三个二维点。")
            elif p.kind in ("circular_holes", "linear_holes"):
                n, d = p.hole_count or 0, p.hole_diameter or 0
                check(1 <= n <= 24 and d > 0, "HOLES", "hole_count", n, "1~24，孔径 > 0",
                      "孔数或孔径无效。")
                if p.kind == "circular_holes":
                    bcd = p.bolt_circle_diameter or 0
                    check(bcd > 0 and (n <= 1 or bcd * math.sin(math.pi / n) > d),
                          "BOLT-01", "bolt_circle_diameter", bcd, "孔间距 > 孔径",
                          "分度圆无效或相邻圆孔重叠。")
                    stock = _radial_stock(previous, step) if cut else None
                    if stock is not None:
                        clearance = any(bcd - d > lo + 2 and bcd + d < hi - 2 for lo, hi in stock)
                        choices = [(lo + hi) / 2 for lo, hi in stock if hi - lo > 2*d + 4]
                        nearest = min(choices, key=lambda x: abs(x-bcd), default=None)
                        outer = max((hi for _, hi in stock), default=0)
                        check(clearance, "BOLT-02" if bcd + d >= outer - 2 else "BOLT-03",
                              "bolt_circle_diameter", bcd, f"该深度可用直径区间 {stock} mm",
                              f"分度圆 {bcd:g} 与孔径 {d:g} 超出该截面材料边界或边距不足。", nearest)
                else:
                    pitch = p.spacing or 0
                    check(n <= 1 or pitch > d, "LIN-01", "spacing", pitch, "> 孔径", "线性孔相交或缺少孔距。")
                    if cut and len(previous) == 1 and previous[0].plane == step.plane and not step.face_index:
                        base = previous[0].profile
                        if base and base.kind in ("rectangle", "centered_rectangle") and base.width and base.height:
                            cx, cy = base.center_x, base.center_y
                            if base.kind == "rectangle":
                                cx, cy = cx + base.width/2, cy + base.height/2
                            check(2*abs(p.center_x-cx) + (n-1)*pitch + d < base.width-4 and
                                  2*abs(p.center_y-cy) + d < base.height-4, "LIN-03", "spacing", pitch,
                                  "边距 > 2 mm", "孔阵列超出板材范围或边距不足。")
            previous.append(step)

    for component in spec.components or [spec]:
        review_part(component)
    return ReviewResult(passed=not issues, passed_count=total-len(issues), total_count=total, issues=issues)
