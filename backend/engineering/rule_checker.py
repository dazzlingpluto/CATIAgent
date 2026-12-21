from __future__ import annotations

import ast
import fnmatch
import operator
from pathlib import Path
from typing import Any

import yaml

from backend.config import load_settings, resolve_path
from backend.engineering.schemas import (
    PlanJSON,
    ReviewIssue,
    ReviewResult,
    SolidBuildSpec,
    SurfaceBuildSpec,
)

_ALLOWED_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_ALLOWED_CMP_OPS = {
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}


def safe_eval_expr(expr: str, env: dict[str, float]) -> bool:
    """Safely evaluate simple arithmetic comparison expressions against numeric variables."""
    tree = ast.parse(expr, mode="eval")

    def _eval_node(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval_node(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise KeyError(node.id)
            return float(env[node.id])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -float(_eval_node(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BIN_OPS:
            return _ALLOWED_BIN_OPS[type(node.op)](
                _eval_node(node.left), _eval_node(node.right)
            )
        if isinstance(node, ast.Compare):
            left = _eval_node(node.left)
            for op, comp in zip(node.ops, node.comparators):
                if type(op) not in _ALLOWED_CMP_OPS:
                    raise ValueError(f"Unsupported operator: {op}")
                right = _eval_node(comp)
                if not _ALLOWED_CMP_OPS[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.BoolOp):
            vals = [_eval_node(v) for v in node.values]
            return all(vals) if isinstance(node.op, ast.And) else any(vals)
        raise ValueError(f"Disallowed AST node: {type(node).__name__}")

    return bool(_eval_node(tree))


class RuleChecker:
    """Deterministic engineering rule & whitelist checker (zero LLM calls)."""

    def __init__(self, param_map_dir: Path | None = None, rules_path: Path | None = None) -> None:
        settings = load_settings()
        self.param_map_dir = param_map_dir or resolve_path(settings["paths"]["param_map_dir"])
        self.rules_path = rules_path or resolve_path(settings["paths"]["rules_path"])

    def load_all_param_maps(self) -> dict[str, dict[str, Any]]:
        maps: dict[str, dict[str, Any]] = {}
        if not self.param_map_dir.exists():
            return maps
        for f in sorted(self.param_map_dir.glob("*.yaml")):
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            part_name = data.get("part_name") or f.stem
            maps[part_name] = data
        return maps

    def load_param_map(self, part_name: str) -> dict[str, Any] | None:
        maps = self.load_all_param_maps()
        if part_name in maps:
            return maps[part_name]
        lower = part_name.lower()
        for k, v in maps.items():
            if k.lower() == lower:
                return v
        return None

    def save_param_map(self, part_name: str, data: dict[str, Any]) -> Path:
        self.param_map_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.param_map_dir / f"{part_name}.yaml"
        out_path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
        return out_path

    def load_rules(self) -> list[dict[str, Any]]:
        if not self.rules_path.exists():
            return []
        data = yaml.safe_load(self.rules_path.read_text(encoding="utf-8")) or {}
        return list(data.get("rules", []))

    def check_plan(
        self,
        plan: PlanJSON,
        current_values: dict[str, float | int] | None = None,
    ) -> ReviewResult:
        if plan.intent == "rollback":
            return ReviewResult(passed=True, passed_count=1, total_count=1, issues=[])

        part_map = self.load_param_map(plan.part)
        if part_map is None:
            return ReviewResult(
                passed=False,
                passed_count=0,
                total_count=1,
                issues=[
                    ReviewIssue(
                        rule_id="SYS-MAP-01",
                        parameter="*",
                        current=plan.part,
                        allowed="已建档零件白名单",
                        message=f"零件 '{plan.part}' 尚未建立参数映射白名单，拒绝自动修改。",
                        suggestion=None,
                        user_explicit=False,
                    )
                ],
            )

        param_entries: list[dict[str, Any]] = part_map.get("parameters", [])
        by_semantic = {p["semantic_name"]: p for p in param_entries if p.get("semantic_name")}
        by_catia = {p["catia_name"]: p for p in param_entries if p.get("catia_name")}

        rules = self.load_rules()
        issues: list[ReviewIssue] = []
        total_checks = 0
        passed_checks = 0

        # Build merged parameter environment (semantic_name -> value) for expression rules
        merged_env: dict[str, float] = {}
        for p in param_entries:
            sname = p.get("semantic_name")
            cname = p.get("catia_name")
            if sname and current_values:
                if sname in current_values and isinstance(current_values[sname], (int, float)):
                    merged_env[sname] = float(current_values[sname])
                elif cname and cname in current_values and isinstance(current_values[cname], (int, float)):
                    merged_env[sname] = float(current_values[cname])
            elif sname and isinstance(p.get("default_value"), (int, float)):
                merged_env[sname] = float(p["default_value"])

        for op in plan.operations:
            if op.op != "set_parameter":
                continue

            entry = by_semantic.get(op.name) or by_catia.get(op.name)
            total_checks += 1
            if entry is None or not entry.get("editable", False):
                issues.append(
                    ReviewIssue(
                        rule_id="SYS-WL-01",
                        parameter=op.name,
                        current=op.value.v if op.value else None,
                        allowed="仅允许修改白名单中 editable=true 的参数",
                        message=f"参数 '{op.name}' 不在 '{plan.part}' 的可调参数白名单中，禁止修改以防止 Loft 衍生特征重建失败。",
                        suggestion=None,
                        user_explicit=op.user_explicit,
                    )
                )
                continue
            passed_checks += 1

            # Provenance check
            total_checks += 1
            if op.value is None or not op.value.source.strip():
                issues.append(
                    ReviewIssue(
                        rule_id="SYS-SRC-01",
                        parameter=op.name,
                        current=None,
                        allowed="必须提供非空 source 来源标识",
                        message=f"参数 '{op.name}' 缺少来源标注（数值+单位+来源三元组校验失败）。",
                        suggestion=entry.get("default_value"),
                        user_explicit=op.user_explicit,
                    )
                )
                continue
            passed_checks += 1

            val = float(op.value.v)
            sname = entry["semantic_name"]
            merged_env[sname] = val

            # Type check for integer parameters
            if entry.get("value_type") == "int" and abs(val - round(val)) > 1e-6:
                total_checks += 1
                issues.append(
                    ReviewIssue(
                        rule_id="SYS-TYPE-01",
                        parameter=sname,
                        current=val,
                        allowed="整数",
                        message=f"参数 '{sname}' 必须为整数（当前 {val}）。",
                        suggestion=int(round(val)),
                        user_explicit=op.user_explicit,
                    )
                )
                continue

            # Param-map bounds check
            lo = entry.get("min_val")
            hi = entry.get("max_val")
            if lo is not None or hi is not None:
                total_checks += 1
                in_lo = lo is None or val >= float(lo)
                in_hi = hi is None or val <= float(hi)
                if not (in_lo and in_hi):
                    suggested = max(float(lo), min(float(hi), val)) if (lo is not None and hi is not None) else (
                        float(lo) if not in_lo else float(hi)
                    )
                    if entry.get("value_type") == "int":
                        suggested = int(round(suggested))
                    issues.append(
                        ReviewIssue(
                            rule_id=f"BOUNDS-{sname}",
                            parameter=sname,
                            current=val,
                            allowed=f"[{lo}, {hi}] {entry.get('unit', '')}".strip(),
                            message=(
                                f"参数 '{sname}' 当前取值 {val} {entry.get('unit', '')} 超出安全范围 "
                                f"[{lo}, {hi}]，建议取 {suggested}。"
                            ),
                            suggestion=suggested,
                            user_explicit=op.user_explicit,
                        )
                    )
                else:
                    passed_checks += 1

            # Engineering rules.yaml range rules targeting this part.param
            full_target = f"{plan.part}.{sname}"
            for rule in rules:
                if rule.get("type") != "range":
                    continue
                pattern = rule.get("target", "")
                if not fnmatch.fnmatch(full_target, pattern):
                    continue
                total_checks += 1
                r_lo = rule.get("min", {}).get("v") if isinstance(rule.get("min"), dict) else rule.get("min")
                r_hi = rule.get("max", {}).get("v") if isinstance(rule.get("max"), dict) else rule.get("max")
                ok_lo = r_lo is None or val >= float(r_lo)
                ok_hi = r_hi is None or val <= float(r_hi)
                if not (ok_lo and ok_hi):
                    suggested = max(float(r_lo), min(float(r_hi), val)) if (r_lo is not None and r_hi is not None) else (
                        float(r_lo) if not ok_lo else float(r_hi)
                    )
                    if entry.get("value_type") == "int":
                        suggested = int(round(suggested))
                    issues.append(
                        ReviewIssue(
                            rule_id=rule["id"],
                            parameter=sname,
                            current=val,
                            allowed=f"[{r_lo}, {r_hi}] ({rule.get('source', '')})",
                            message=f"[{rule['id']}] {rule.get('message', '违反工艺规范')}（当前 {val}，允许 [{r_lo}, {r_hi}]，建议取 {suggested}）。",
                            suggestion=suggested,
                            user_explicit=op.user_explicit,
                        )
                    )
                else:
                    passed_checks += 1

        # Expression rules across combined parameters
        for rule in rules:
            if rule.get("type") != "expr":
                continue
            part_pat = rule.get("part_pattern", "*")
            if not fnmatch.fnmatch(plan.part, part_pat):
                continue
            expr = rule.get("expr", "")
            try:
                ok_expr = safe_eval_expr(expr, merged_env)
            except KeyError:
                # Rule references variables not present on this part
                continue
            total_checks += 1
            if ok_expr:
                passed_checks += 1
            else:
                issues.append(
                    ReviewIssue(
                        rule_id=rule["id"],
                        parameter=",".join(rule.get("params", [])) or plan.part,
                        current={k: merged_env.get(k) for k in rule.get("params", []) if k in merged_env},
                        allowed=expr,
                        message=f"[{rule['id']}] {rule.get('message', '表达式校验未通过')}（约束：{expr}）",
                        suggestion=None,
                        user_explicit=any(op.user_explicit for op in plan.operations),
                    )
                )

        return ReviewResult(
            passed=len(issues) == 0,
            passed_count=passed_checks,
            total_count=max(total_checks, len(issues) + passed_checks),
            issues=issues,
        )

    def check_solid_spec(self, spec: SolidBuildSpec) -> ReviewResult:
        from backend.engineering.solid_review import review_solid

        return review_solid(spec)

    def check_surface_spec(self, spec: SurfaceBuildSpec) -> ReviewResult:
        """Deterministic pre-build check for GSD SurfaceBuildSpec (5-layer chain)."""
        issues: list[ReviewIssue] = []
        total = 0
        passed = 0

        total += 1
        if spec.surface_op == "loft" and len(spec.sections) < 2:
            issues.append(
                ReviewIssue(
                    rule_id="BUILD-GSD-01",
                    parameter="sections",
                    current=len(spec.sections),
                    allowed=">= 2 个截面曲线",
                    message="多截面曲面(Loft)至少需要 2 个截面（如根弦与梢弦截面）。",
                    user_explicit=True,
                )
            )
        elif not spec.sections:
            issues.append(
                ReviewIssue(
                    rule_id="BUILD-GSD-01",
                    parameter="sections",
                    current=0,
                    allowed=">= 1 个截面曲线",
                    message="至少需要 1 个空间截面曲线。",
                    user_explicit=True,
                )
            )
        else:
            passed += 1

        if spec.surface_op == "loft" and len(spec.sections) >= 2:
            zs = [s.z_offset for s in spec.sections]
            # Explicit XYZ sections can be normal to X or Y instead of Z.
            if all(s.kind == "points" and s.points and all(len(pt) == 3 for pt in s.points)
                   for s in spec.sections):
                axes = [[sum(pt[i] for pt in s.points) / len(s.points) for s in spec.sections]
                        for i in range(3) if all(len({pt[i] for pt in s.points}) == 1 for s in spec.sections)]
                if axes:
                    zs = max(axes, key=lambda values: max(values) - min(values))
            total += 1
            if max(zs) - min(zs) < 5.0:
                issues.append(
                    ReviewIssue(
                        rule_id="BUILD-GSD-SPAN",
                        parameter="z_offset",
                        current=max(zs) - min(zs),
                        allowed=">= 5.0 mm",
                        message="放样截面之间展向距离过小，无法生成有效曲面。",
                        suggestion=200.0,
                        user_explicit=True,
                    )
                )
            else:
                passed += 1

        for sec in spec.sections:
            total += 1
            if sec.kind == "naca4":
                digits = "".join(c for c in sec.naca_code if c.isdigit())
                if len(digits) != 4:
                    issues.append(
                        ReviewIssue(
                            rule_id="BUILD-GSD-NACA",
                            parameter=f"{sec.name}.naca_code",
                            current=sec.naca_code,
                            allowed="4位数字 (如 2412 / 0012)",
                            message=f"NACA 翼型编号 '{sec.naca_code}' 格式无效。",
                            suggestion="2412",
                            user_explicit=True,
                        )
                    )
                    continue
                if sec.chord <= 10.0:
                    issues.append(
                        ReviewIssue(
                            rule_id="BUILD-GSD-CHORD",
                            parameter=f"{sec.name}.chord",
                            current=sec.chord,
                            allowed="> 10 mm",
                            message=f"截面弦长 {sec.chord} mm 过小。",
                            suggestion=150.0,
                            user_explicit=True,
                        )
                    )
                    continue
            if sec.num_points < 7 and sec.kind != "points":
                issues.append(
                    ReviewIssue(
                        rule_id="BUILD-GSD-PTS",
                        parameter=f"{sec.name}.num_points",
                        current=sec.num_points,
                        allowed=">= 7",
                        message="样条曲线通过点数不少于 7 个以保证光顺性。",
                        suggestion=21,
                    )
                )
                continue
            passed += 1

        if spec.solidify == "thick_surface":
            total += 1
            if not (1.0 <= spec.thickness <= 30.0):
                issues.append(
                    ReviewIssue(
                        rule_id="BUILD-GSD-THK",
                        parameter="thickness",
                        current=spec.thickness,
                        allowed="[1.0, 30.0] mm",
                        message=f"曲面加厚厚度 {spec.thickness} mm 超出安全区间 [1.0, 30.0] mm，易在前后缘发生局部自交。",
                        suggestion=max(1.0, min(30.0, spec.thickness)),
                        user_explicit=True,
                    )
                )
            else:
                passed += 1

        total += 1
        if not (0.005 <= spec.join_tolerance <= 0.2):
            issues.append(
                ReviewIssue(
                    rule_id="BUILD-GSD-TOL",
                    parameter="join_tolerance",
                    current=spec.join_tolerance,
                    allowed="[0.005, 0.2] mm",
                    message=f"缝合容差 {spec.join_tolerance} mm 超出推荐区间 [0.005, 0.2] mm。",
                    suggestion=0.05,
                )
            )
        else:
            passed += 1

        return ReviewResult(
            passed=len(issues) == 0,
            passed_count=passed,
            total_count=max(total, len(issues) + passed),
            issues=issues,
        )


def diagnose_gsd_failure(error_msg: str, spec: SurfaceBuildSpec) -> str:
    """Map CATIA GSD ThickSurface/CloseSurface failures to actionable root-cause guidance."""
    low = error_msg.lower()
    if "thick" in low or "offset" in low or "curvature" in low or "加厚" in error_msg:
        return (
            f"加厚失败根因分析（参考表 6）：当前厚度 {spec.thickness} mm 可能大于截面局部最小曲率半径（常见于翼型前缘或后缘尖角），"
            "建议减小加厚厚度（如 1.0~1.5 mm）、改用封闭曲面(CloseSurface)或增大截面弦长。"
        )
    if "loft" in low or "多截面" in error_msg or "twist" in low:
        return "放样失败：各截面样条参数化方向或闭合点未对齐，建议保持各截面点数与闭合标志一致。"
    if "spline" in low:
        return "样条构造失败：存在重合点或点数不足，建议检查空间点坐标间距并保证每段至少 7 个通过点。"
    return f"CATIA 曲面构造异常：{error_msg}"
