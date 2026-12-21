from __future__ import annotations

import json
import math
import re
import time
from typing import Any

from openai import OpenAI

from backend.config import PROJECT_ROOT, load_settings
from backend.engineering.wing_skin import is_skin_request, skin_spec
from backend.engineering.schemas import (
    OperationItem,
    PlanJSON,
    ProfileSpec,
    SolidBuildSpec,
    SolidStep,
    SurfaceBuildSpec,
    SurfaceSectionSpec,
    UserParamSpec,
    ValueWithSource,
)

# Optional convenience aliases for built-in example parts (never restricts arbitrary parts)
EXAMPLE_PART_ALIASES: dict[str, list[str]] = {
    "aileron_rib": ["副翼翼肋", "副翼肋"],
    "gear_rib": ["起落架翼肋", "齿轮舱翼肋", "起落架舱翼肋"],
    "bomb_rib": ["弹舱翼肋", "炸弹舱翼肋"],
    "hydra_rib": ["液压翼肋", "液压舱翼肋"],
    "aileron_pin": ["副翼销钉", "副翼销"],
    "gear_pin": ["起落架销钉", "起落架销"],
    "rib_beams": ["翼肋梁", "主梁", "翼梁"],
    "beams_aileron": ["副翼梁"],
    "aileron_skin": ["副翼蒙皮"],
    "tank_skin": ["油箱蒙皮"],
    "wheel": ["机轮", "起落架轮"],
    "wing_loft_taper": ["主翼外形", "机翼外形", "主翼气动"],
    "wing_iyi": ["装配体", "整个机翼", "动力翼段", "整翼", "wing_iyi"],
}


def _load_prompt(filename: str) -> str:
    p = PROJECT_ROOT / "backend" / "prompts" / filename
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _extract_num(text: str, patterns: list[str], default: float) -> float:
    for pat in patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            try:
                return float(m.group(1))
            except Exception:
                continue
    return default


class DualLLMClient:
    """Supports DeepSeek OpenAI-compatible JSON mode and deterministic Offline Demo fallback."""

    def __init__(self, force_offline: bool = False) -> None:
        self.settings = load_settings()
        self.force_offline = force_offline

    def active_mode(self) -> str:
        if self.force_offline:
            return "offline_demo"
        self.settings = load_settings()
        llm_cfg = self.settings.get("llm", {})
        api_key = (llm_cfg.get("api_key") or "").strip()
        demo_mode = bool(llm_cfg.get("demo_mode", True))
        if api_key and not demo_mode:
            return "deepseek"
        return "offline_demo"

    def _deepseek_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        self.settings = load_settings()
        llm_cfg = self.settings["llm"]
        client = OpenAI(
            api_key=llm_cfg["api_key"],
            base_url=llm_cfg.get("base_url", "https://api.deepseek.com"),
            timeout=60.0,
        )
        model = llm_cfg.get("model", "deepseek-flash")
        temperature = float(llm_cfg.get("temperature", 0.1))

        last_err: Exception | None = None
        for attempt in range(2):
            extra = "" if attempt == 0 else "\n注意：上一次输出不是合法 JSON，请仅输出严格合法的 JSON。"
            resp = client.chat.completions.create(
                model=model,
                temperature=temperature,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt + extra},
                ],
            )
            content = (resp.choices[0].message.content or "{}").strip()
            if content.startswith("```"):
                content = re.sub(
                    r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE | re.DOTALL
                ).strip()
            try:
                return json.loads(content)
            except json.JSONDecodeError as exc:
                last_err = exc
        raise ValueError(f"DeepSeek failed to return valid JSON: {last_err}")

    def test_connection(self) -> dict[str, Any]:
        self.settings = load_settings()
        llm_cfg = self.settings.get("llm", {})
        api_key = (llm_cfg.get("api_key") or "").strip()
        model = llm_cfg.get("model", "deepseek-flash")
        base_url = llm_cfg.get("base_url", "https://api.deepseek.com")
        if not api_key:
            return {
                "ok": False,
                "model": model,
                "error": "尚未配置 DEEPSEEK_API_KEY，请先填入并保存。",
            }
        t0 = time.perf_counter()
        try:
            client = OpenAI(api_key=api_key, base_url=base_url, timeout=30.0)
            resp = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": "Reply with OK"}],
                max_tokens=16,
                stream=False,
            )
            reply = (resp.choices[0].message.content or "").strip()
            return {
                "ok": True,
                "model": getattr(resp, "model", model) or model,
                "reply": reply,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        except Exception as exc:
            return {
                "ok": False,
                "model": model,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "error": str(exc),
            }

    def route_intent(
        self,
        user_query: str,
        available_parts: list[str],
        active_part: str = "",
        part_display_names: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if is_skin_request(user_query):
            return {"intent":"create_surface","part":"","rationale":"使用本地翼段的两组截面坐标。","mode":"offline_demo"}
        mode = self.active_mode()
        if mode == "deepseek":
            try:
                sys_p = _load_prompt("chief_v1.md")
                disp_summary = ", ".join(
                    f"{p}({(part_display_names or {}).get(p, p)})" for p in available_parts
                )
                usr_p = (
                    f"当前工作区可用零件: {disp_summary}\n"
                    f"当前焦点零件 (active_part): {active_part or '无'}\n"
                    f"用户指令: {user_query}"
                )
                parsed = self._deepseek_json(sys_p, usr_p)
                if parsed.get("intent") in (
                    "query",
                    "modify",
                    "rollback",
                    "create_solid",
                    "create_surface",
                    "chat",
                ):
                    parsed["mode"] = "deepseek"
                    return parsed
            except Exception as exc:
                res = self._heuristic_route(
                    user_query, available_parts, active_part=active_part, part_display_names=part_display_names
                )
                res["fallback_reason"] = str(exc)
                return res
        return self._heuristic_route(
            user_query, available_parts, active_part=active_part, part_display_names=part_display_names
        )

    def _heuristic_route(
        self,
        user_query: str,
        available_parts: list[str],
        active_part: str = "",
        part_display_names: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        q = user_query.strip()
        q_low = q.lower()

        part = ""
        # 1. Exact or display-name match against ALL workspace parts (generated, imported, example)
        for p_name in available_parts:
            if p_name.lower() in q_low:
                part = p_name
                break
        if not part and part_display_names:
            for p_name, disp in part_display_names.items():
                if disp and disp.lower() in q_low and p_name in available_parts:
                    part = p_name
                    break
        # 2. Example aliases
        if not part:
            for p_name, aliases in EXAMPLE_PART_ALIASES.items():
                if any(a.lower() in q_low for a in aliases):
                    if p_name == "wing_iyi" or p_name in available_parts:
                        part = p_name
                        break
        # 3. Context pronouns ("刚才", "当前")
        if not part and active_part and any(k in q for k in ("刚才", "刚刚", "当前", "这个零件", "刚生成", "刚导入")):
            part = active_part

        if any(k in q for k in ("撤销", "回滚", "还原", "恢复上一", "rollback", "undo")):
            target_rb = part or active_part or (available_parts[0] if available_parts else "")
            return {
                "intent": "rollback",
                "part": target_rb,
                "query_focus": "",
                "rationale": f"识别到回滚指令，将恢复 `{target_rb}` 至上一版本。",
                "mode": "offline_demo",
            }

        is_ref_pronoun = any(k in q for k in ("刚才", "刚刚", "当前", "这个零件", "刚生成", "刚导入"))
        is_modify = any(
            k in q
            for k in ("改", "调", "设置", "设为", "增加", "减小", "加大", "缩小", "减重", "变成", "换为")
        )
        is_create = (
            any(k in q for k in ("新建", "创建", "从零", "做一个", "造一个", "建立一个"))
            or (("生成" in q or "建模" in q) and not is_ref_pronoun and not is_modify)
        )
        is_surface_kw = any(
            k in q_low for k in ("naca", "曲面", "创成式", "gsd", "放样", "蒙皮", "整流罩", "翼型", "翼面", "loft")
        )
        if is_create and is_surface_kw:
            return {
                "intent": "create_surface",
                "part": "",
                "query_focus": "",
                "rationale": "识别到创成式曲面从零建模需求，将按五层对象链生成曲面/加厚实体。",
                "mode": "offline_demo",
            }
        if is_create:
            return {
                "intent": "create_solid",
                "part": "",
                "query_focus": "",
                "rationale": "识别到实体特征从零建模需求，将生成参数化三维实体零件。",
                "mode": "offline_demo",
            }

        is_query = any(
            k in q_low
            for k in (
                "有哪些",
                "多少",
                "什么",
                "列出",
                "查看",
                "查询",
                "看看",
                "能调",
                "参数",
                "多重",
                "体积",
                "特征",
                "规范",
                "标准",
                "铝合金",
                "7075",
                "2024",
                "6061",
                "密度",
                "屈曲",
                "加工",
                "圆角",
                "加厚失败",
                "根因",
                "原因",
                "相邻",
                "案例",
                "知识",
                "图谱",
                "材料",
                "工程图",
                "查",
                "?",
                "？",
            )
        )

        if is_modify and not ("能调哪些" in q or "有哪些参数" in q):
            target_mod = part or active_part or (available_parts[0] if available_parts else "")
            return {
                "intent": "modify",
                "part": target_mod,
                "query_focus": "",
                "rationale": f"识别到参数修改意图，锁定目标零件 `{target_mod}`。",
                "mode": "offline_demo",
            }

        # Pure knowledge/troubleshooting query without explicit part name
        is_pure_kb = not part and any(
            k in q_low
            for k in (
                "规范",
                "标准",
                "铝合金",
                "7075",
                "2024",
                "6061",
                "密度",
                "屈曲",
                "加工",
                "圆角",
                "加厚失败",
                "根因",
                "原因",
                "案例",
                "知识",
                "图谱",
                "材料",
                "工程图",
                "壁厚",
            )
        )
        if is_pure_kb:
            return {
                "intent": "query",
                "part": "",
                "query_focus": q,
                "rationale": "识别到工程规范/知识图谱检索问题，交由知识专家检索规范库与案例库作答。",
                "mode": "offline_demo",
            }

        if is_query or part:
            return {
                "intent": "query",
                "part": part or active_part or "wing_iyi",
                "query_focus": q,
                "rationale": f"识别到工程查询意图，查询对象 `{part or active_part or 'wing_iyi'}`。",
                "mode": "offline_demo",
            }

        return {
            "intent": "chat",
            "part": "",
            "query_focus": q,
            "rationale": "识别为常规对话请求。",
            "mode": "offline_demo",
        }

    def generate_plan(
        self,
        user_query: str,
        part_name: str,
        param_map: dict[str, Any],
        current_values: dict[str, Any],
        rules: list[dict[str, Any]],
        errors: list[str] | None = None,
        iteration: int = 0,
        rag_knowledge: list[dict[str, Any]] | None = None,
        kg_cases: dict[str, Any] | None = None,
    ) -> PlanJSON:
        mode = self.active_mode()
        editable_params = [p for p in param_map.get("parameters", []) if p.get("editable")]

        if mode == "deepseek":
            try:
                sys_p = _load_prompt("planner_v1.md")
                rag_brief = [
                    {"source": h.get("source"), "title": h.get("title"), "content": h.get("content", "")[:260]}
                    for h in (rag_knowledge or [])[:4]
                ]
                kg_brief = {
                    "adjacent_parts": [a.get("part_name") for a in (kg_cases or {}).get("adjacent_parts", [])],
                    "failure_warnings": (kg_cases or {}).get("failure_warnings", [])[:3],
                    "similar_success_cases": (kg_cases or {}).get("similar_success_cases", [])[:2],
                }
                ctx = {
                    "part_name": part_name,
                    "editable_parameters": editable_params,
                    "current_values": current_values,
                    "applicable_rules": rules,
                    "rag_knowledge": rag_brief,
                    "kg_cases": kg_brief,
                    "iteration": iteration,
                    "previous_errors": errors or [],
                }
                usr_p = (
                    f"用户需求: {user_query}\n"
                    f"上下文 JSON:\n{json.dumps(ctx, ensure_ascii=False, indent=2)}"
                )
                raw = self._deepseek_json(sys_p, usr_p)
                return PlanJSON.model_validate(raw)
            except Exception:
                pass

        return self._heuristic_plan(
            user_query=user_query,
            part_name=part_name,
            editable_params=editable_params,
            errors=errors or [],
            iteration=iteration,
            rag_knowledge=rag_knowledge,
            kg_cases=kg_cases,
        )

    def _heuristic_plan(
        self,
        user_query: str,
        part_name: str,
        editable_params: list[dict[str, Any]],
        errors: list[str],
        iteration: int,
        rag_knowledge: list[dict[str, Any]] | None = None,
        kg_cases: dict[str, Any] | None = None,
    ) -> PlanJSON:
        ops: list[OperationItem] = []
        q_low = user_query.lower()

        clauses = [c.strip() for c in re.split(r"[，,。；;、和且]+", user_query) if c.strip()]
        matched_params: set[str] = set()

        for clause in clauses:
            c_low = clause.lower()
            nums = re.findall(r"[-+]?\d+(?:\.\d+)?", clause)
            if not nums:
                continue
            val_num = float(nums[-1])

            best_p: dict[str, Any] | None = None
            best_score = 0
            for p in editable_params:
                keywords = [
                    p.get("semantic_name", ""),
                    p.get("display_name", ""),
                    *p.get("aliases", []),
                ]
                score = 0
                for kw in keywords:
                    kw_s = str(kw).strip().lower()
                    if kw_s and kw_s in c_low:
                        score = max(score, len(kw_s))
                if score > best_score:
                    best_score = score
                    best_p = p

            if best_p is not None:
                sname = best_p["semantic_name"]
                if sname in matched_params:
                    continue
                matched_params.add(sname)
                v_cast: float | int = (
                    int(round(val_num)) if best_p.get("value_type") == "int" else val_num
                )
                ops.append(
                    OperationItem(
                        op="set_parameter",
                        name=sname,
                        value=ValueWithSource(
                            v=v_cast,
                            unit=best_p.get("unit", "mm"),
                            source="user",
                        ),
                        user_explicit=True,
                    )
                )

        if not ops and editable_params:
            nums = re.findall(r"[-+]?\d+(?:\.\d+)?", user_query)
            if nums:
                val_num = float(nums[-1])
                for p in editable_params:
                    kws = [p.get("semantic_name", ""), p.get("display_name", ""), *p.get("aliases", [])]
                    if any(str(kw).lower() in q_low for kw in kws if kw):
                        v_cast = int(round(val_num)) if p.get("value_type") == "int" else val_num
                        ops.append(
                            OperationItem(
                                op="set_parameter",
                                name=p["semantic_name"],
                                value=ValueWithSource(v=v_cast, unit=p.get("unit", "mm"), source="user"),
                                user_explicit=True,
                            )
                        )
                        break

        if errors and iteration > 0 and ops:
            by_name = {p["semantic_name"]: p for p in editable_params}
            fixed_ops: list[OperationItem] = []
            for op in ops:
                p = by_name.get(op.name)
                if p and op.value is not None:
                    lo = p.get("min_val")
                    hi = p.get("max_val")
                    nv = float(op.value.v)
                    if lo is not None:
                        nv = max(float(lo), nv)
                    if hi is not None:
                        nv = min(float(hi), nv)
                    v_cast = int(round(nv)) if p.get("value_type") == "int" else nv
                    fixed_ops.append(
                        OperationItem(
                            op="set_parameter",
                            name=op.name,
                            value=ValueWithSource(v=v_cast, unit=op.value.unit, source=f"plan:iter{iteration}"),
                            user_explicit=False,
                        )
                    )
                else:
                    fixed_ops.append(op)
            ops = fixed_ops

        kb_note = ""
        if rag_knowledge:
            kb_note += f" 参考规范 [{rag_knowledge[0].get('source', '')}]。"
        warns = (kg_cases or {}).get("failure_warnings") or []
        if warns:
            kb_note += f" 已比对历史避坑案例（{warns[0].get('root_cause', '')}）。"

        rationale = (
            f"从自然语言解析出 {len(ops)} 项参数操作（离线演示解析器）。{kb_note}"
            if ops
            else "未能从指令中匹配到可调白名单参数，请在模型中心确认参数语义别名或指定具体参数。"
        )
        return PlanJSON(
            intent="modify",
            part=part_name,
            operations=ops,
            checks=["rebuild_ok", "mass_delta"],
            rationale=rationale,
        )

    def generate_solid_spec(
        self,
        user_query: str,
        errors: list[str] | None = None,
        iteration: int = 0,
        rag_knowledge: list[dict[str, Any]] | None = None,
        kg_cases: dict[str, Any] | None = None,
    ) -> SolidBuildSpec:
        if self.active_mode() == "deepseek":
            try:
                sys_p = _load_prompt("builder_solid_v1.md")
                kb_ctx = {
                    "rag_knowledge": [
                        {"source": h.get("source"), "content": h.get("content", "")[:220]}
                        for h in (rag_knowledge or [])[:3]
                    ],
                    "kg_failure_warnings": (kg_cases or {}).get("failure_warnings", [])[:2],
                }
                usr_p = (
                    f"用户需求: {user_query}\n迭代轮次: {iteration}\n上一轮错误: {errors or []}\n"
                    f"工程知识参考:\n{json.dumps(kb_ctx, ensure_ascii=False, indent=2)}"
                )
                raw = self._deepseek_json(sys_p, usr_p)
                return SolidBuildSpec.model_validate(raw)
            except Exception:
                pass
        return self._heuristic_solid_spec(user_query)

    def _heuristic_solid_spec(self, q: str) -> SolidBuildSpec:
        ts_suffix = str(int(time.time()) % 10000)

        # 1. Flange (法兰盘)
        if any(k in q for k in ("法兰", "flange", "圆盘")):
            outer_d = _extract_num(q, [r"外径\s*[:：]?\s*(\d+(?:\.\d+)?)", r"外圆\s*(\d+(?:\.\d+)?)"], 120.0)
            thick = _extract_num(q, [r"(?:厚度|板厚|厚)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 15.0)
            inner_d = _extract_num(q, [r"(?:中心孔|内孔|内径|中心通孔)\s*(?:直径)?\s*[:：]?\s*(\d+(?:\.\d+)?)"], 40.0)
            bcd = _extract_num(q, [r"(?:分度圆|分布圆|节圆)\s*(?:直径)?\s*[:：]?\s*(\d+(?:\.\d+)?)"], round((outer_d + inner_d) / 2.0, 1))
            h_cnt = int(round(_extract_num(q, [r"(\d+)\s*个"], 6)))
            h_d = _extract_num(q, [r"(?:螺栓孔|安装孔|小孔)?\s*(?:直径|Φ|φ)\s*(\d+(?:\.\d+)?)\s*(?:mm)?\s*(?:的)?(?:螺栓孔|安装孔|孔)", r"个\s*(?:直径|Φ|φ)?\s*(\d+(?:\.\d+)?)"], 10.0)
            return SolidBuildSpec(
                part_name=f"gen_flange_{ts_suffix}",
                display_name="参数化法兰盘",
                category="AI生成实体",
                description=f"外径 {outer_d}mm、厚 {thick}mm、中心孔 {inner_d}mm、分度圆 {bcd}mm 均布 {h_cnt}×Φ{h_d}mm 螺栓孔",
                parameters=[
                    UserParamSpec(
                        name="Flange_Thickness",
                        display_name="法兰厚度",
                        value=thick,
                        unit="mm",
                        min_val=2.0,
                        max_val=80.0,
                        aliases=["厚度", "板厚", "法兰厚度", "高度"],
                    )
                ],
                steps=[
                    SolidStep(
                        op="pad",
                        name="Flange_Base",
                        plane="xy",
                        profile=ProfileSpec(kind="ring", outer_diameter=outer_d, inner_diameter=inner_d),
                        height_or_depth=thick,
                        param_name="Flange_Thickness",
                    ),
                    SolidStep(
                        op="pocket",
                        name="Bolt_Holes",
                        plane="xy",
                        profile=ProfileSpec(
                            kind="circular_holes",
                            bolt_circle_diameter=bcd,
                            hole_diameter=h_d,
                            hole_count=h_cnt,
                        ),
                        through_all=True,
                    ),
                ],
                rationale="离线解析：环形拉伸基体 + 分度圆均布螺栓孔切除，已绑定参数 Flange_Thickness。",
            )

        # 2. Perforated rib / plate (翼肋 / 多孔板)
        if any(k in q for k in ("翼肋", "减轻孔", "孔板", "rib")):
            length = _extract_num(q, [r"(?:长|长度)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 240.0)
            width = _extract_num(q, [r"(?:宽|宽度|高|高度)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 70.0)
            thick = _extract_num(q, [r"(?:厚度|板厚|厚)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 6.0)
            h_cnt = int(round(_extract_num(q, [r"(\d+)\s*个"], 3)))
            h_d = _extract_num(q, [r"(?:直径|Φ|φ)\s*(\d+(?:\.\d+)?)\s*(?:mm)?\s*(?:的)?(?:减轻孔|通孔|孔)"], 32.0)
            spacing = round((length - h_d - 30.0) / max(1, h_cnt - 1), 1) if h_cnt > 1 else 0.0
            return SolidBuildSpec(
                part_name=f"gen_rib_plate_{ts_suffix}",
                display_name="参数化多孔翼肋板",
                category="AI生成实体",
                description=f"长 {length}mm、宽 {width}mm、厚 {thick}mm，均布 {h_cnt}×Φ{h_d}mm 减轻孔",
                parameters=[
                    UserParamSpec(
                        name="Plate_Thickness",
                        display_name="翼肋板厚",
                        value=thick,
                        unit="mm",
                        min_val=1.5,
                        max_val=50.0,
                        aliases=["厚度", "板厚", "壁厚", "高度"],
                    )
                ],
                steps=[
                    SolidStep(
                        op="pad",
                        name="Rib_Plate",
                        plane="xy",
                        profile=ProfileSpec(kind="centered_rectangle", width=length, height=width),
                        height_or_depth=thick,
                        param_name="Plate_Thickness",
                    ),
                    SolidStep(
                        op="pocket",
                        name="Lightening_Holes",
                        plane="xy",
                        profile=ProfileSpec(
                            kind="linear_holes",
                            hole_diameter=h_d,
                            hole_count=h_cnt,
                            spacing=spacing,
                        ),
                        through_all=True,
                    ),
                ],
                rationale="离线解析：居中矩形板拉伸 + 线性阵列减轻孔切除，已绑定参数 Plate_Thickness。",
            )

        # 3. Stepped Shaft (阶梯轴 / 旋转体)
        if any(k in q for k in ("阶梯轴", "旋转体", "轴", "shaft")):
            d1 = _extract_num(q, [r"大端(?:直径|Φ)?\s*(\d+(?:\.\d+)?)", r"直径\s*(\d+(?:\.\d+)?)"], 40.0)
            l1 = _extract_num(q, [r"大端长(?:度)?\s*(\d+(?:\.\d+)?)", r"长(?:度)?\s*(\d+(?:\.\d+)?)"], 60.0)
            d2 = _extract_num(q, [r"小端(?:直径|Φ)?\s*(\d+(?:\.\d+)?)"], round(d1 * 0.65, 1))
            l2 = _extract_num(q, [r"小端长(?:度)?\s*(\d+(?:\.\d+)?)"], 50.0)
            r1, r2 = d1 / 2.0, d2 / 2.0
            return SolidBuildSpec(
                part_name=f"gen_shaft_{ts_suffix}",
                display_name="参数化阶梯轴",
                category="AI生成实体",
                description=f"两段阶梯轴：Φ{d1}×{l1}mm + Φ{d2}×{l2}mm",
                parameters=[],
                steps=[
                    SolidStep(
                        op="shaft",
                        name="Stepped_Shaft",
                        plane="xy",
                        profile=ProfileSpec(
                            kind="polyline",
                            points=[[0, 0], [l1, 0], [l1 + l2, 0], [l1 + l2, r2], [l1, r2], [l1, r1], [0, r1]],
                        ),
                        angle_deg=360.0,
                        revolve_axis="x",
                    )
                ],
                rationale="离线解析：半剖面折线绕 X 中心线 360° 旋转体。",
            )

        # 4. Pin / Cylinder (销钉 / 圆柱)
        if any(k in q for k in ("销钉", "销", "圆柱", "pin", "cylinder")):
            dia = _extract_num(q, [r"(?:直径|Φ|φ)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 20.0)
            length = _extract_num(q, [r"(?:长|长度|高|高度)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 80.0)
            return SolidBuildSpec(
                part_name=f"gen_pin_{ts_suffix}",
                display_name="参数化圆柱销钉",
                category="AI生成实体",
                description=f"Φ{dia}×{length}mm 圆柱销钉",
                parameters=[
                    UserParamSpec(
                        name="Pin_Length",
                        display_name="销钉长度",
                        value=length,
                        unit="mm",
                        min_val=10.0,
                        max_val=500.0,
                        aliases=["长度", "总长", "高度", "厚度"],
                    )
                ],
                steps=[
                    SolidStep(
                        op="pad",
                        name="Pin_Body",
                        plane="xy",
                        profile=ProfileSpec(kind="circle", diameter=dia),
                        height_or_depth=length,
                        param_name="Pin_Length",
                    )
                ],
                rationale="离线解析：圆草图拉伸成圆柱，已绑定参数 Pin_Length。",
            )

        # 5. Generic block / plate (通用长方体/底座)
        w = _extract_num(q, [r"(?:长|长度)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 120.0)
        h = _extract_num(q, [r"(?:宽|宽度)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 80.0)
        t = _extract_num(q, [r"(?:高|高度|厚|厚度)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 20.0)
        return SolidBuildSpec(
            part_name=f"gen_block_{ts_suffix}",
            display_name="参数化矩形基座",
            category="AI生成实体",
            description=f"{w}×{h}×{t} mm 参数化矩形基座",
            parameters=[
                UserParamSpec(
                    name="Block_Thickness",
                    display_name="基座厚度",
                    value=t,
                    unit="mm",
                    min_val=1.5,
                    max_val=200.0,
                    aliases=["厚度", "高度", "板厚"],
                )
            ],
            steps=[
                SolidStep(
                    op="pad",
                    name="Base_Block",
                    plane="xy",
                    profile=ProfileSpec(kind="centered_rectangle", width=w, height=h),
                    height_or_depth=t,
                    param_name="Block_Thickness",
                )
            ],
            rationale="离线解析：居中矩形拉伸体，已绑定参数 Block_Thickness。",
        )

    def generate_surface_spec(
        self,
        user_query: str,
        errors: list[str] | None = None,
        iteration: int = 0,
        rag_knowledge: list[dict[str, Any]] | None = None,
        kg_cases: dict[str, Any] | None = None,
    ) -> SurfaceBuildSpec:
        if is_skin_request(user_query):
            return skin_spec()
        if self.active_mode() == "deepseek":
            try:
                sys_p = _load_prompt("builder_gsd_v1.md")
                kb_ctx = {
                    "rag_knowledge": [
                        {"source": h.get("source"), "content": h.get("content", "")[:220]}
                        for h in (rag_knowledge or [])[:3]
                    ],
                    "kg_failure_warnings": (kg_cases or {}).get("failure_warnings", [])[:2],
                }
                usr_p = (
                    f"用户需求: {user_query}\n迭代轮次: {iteration}\n上一轮错误: {errors or []}\n"
                    f"工程知识参考:\n{json.dumps(kb_ctx, ensure_ascii=False, indent=2)}"
                )
                raw = self._deepseek_json(sys_p, usr_p)
                return SurfaceBuildSpec.model_validate(raw)
            except Exception:
                pass
        return self._heuristic_surface_spec(user_query, errors=errors or [], iteration=iteration)

    def _heuristic_surface_spec(
        self,
        q: str,
        errors: list[str] | None = None,
        iteration: int = 0,
    ) -> SurfaceBuildSpec:
        ts_suffix = str(int(time.time()) % 10000)

        # Check NACA 4-digit code
        m_naca = re.search(r"NACA\s*[- ]?\s*(\d{4})", q, flags=re.IGNORECASE)
        if m_naca or any(k in q for k in ("翼型", "机翼", "翼面", "蒙皮")):
            code = m_naca.group(1) if m_naca else "2412"
            root_c = _extract_num(q, [r"根弦(?:长)?\s*[:：]?\s*(\d+(?:\.\d+)?)"], 300.0)
            tip_c = _extract_num(q, [r"梢弦(?:长)?\s*[:：]?\s*(\d+(?:\.\d+)?)"], 180.0)
            span = _extract_num(q, [r"(?:展长|翼展|半展长)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 600.0)
            sweep_deg = _extract_num(q, [r"后掠\s*[:：]?\s*(\d+(?:\.\d+)?)\s*(?:度|deg|°)"], 15.0)
            twist_deg = _extract_num(q, [r"扭转\s*[:：]?\s*([-+]?\d+(?:\.\d+)?)\s*(?:度|deg|°)"], 0.0)
            thick = _extract_num(q, [r"(?:加厚|厚度|蒙皮厚|壁厚)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 2.0)

            solidify = "thick_surface"
            if any(k in q for k in ("封闭实体", "实心", "close_surface")):
                solidify = "close_surface"
            elif any(k in q for k in ("仅曲面", "不加厚", "纯曲面")):
                solidify = "none"

            if errors and iteration > 0 and thick > 1.5:
                thick = max(1.0, round(thick * 0.6, 2))

            x_tip = round(span * math.tan(math.radians(sweep_deg)), 2)
            return SurfaceBuildSpec(
                part_name=f"gen_naca{code}_wing_{ts_suffix}",
                display_name=f"NACA {code} 创成式机翼蒙皮",
                category="AI生成曲面",
                description=f"NACA {code}：根弦 {root_c}mm、梢弦 {tip_c}mm、展长 {span}mm、后掠 {sweep_deg}°，{solidify} ({thick}mm)",
                surface_op="loft",
                sections=[
                    SurfaceSectionSpec(
                        name="Root",
                        kind="naca4",
                        naca_code=code,
                        chord=root_c,
                        x_offset=0.0,
                        y_offset=0.0,
                        z_offset=0.0,
                        twist_deg=0.0,
                        num_points=21,
                        closed=True,
                    ),
                    SurfaceSectionSpec(
                        name="Tip",
                        kind="naca4",
                        naca_code=code,
                        chord=tip_c,
                        x_offset=x_tip,
                        y_offset=0.0,
                        z_offset=span,
                        twist_deg=twist_deg,
                        num_points=21,
                        closed=True,
                    ),
                ],
                solidify=solidify,
                thickness=thick,
                join_tolerance=0.05,
                rationale=f"离线解析：NACA {code} 空间点 → 闭合样条 → 多截面放样(Loft) → {solidify}。",
            )

        # Generic lofted circular/elliptical fairing / duct
        r1 = _extract_num(q, [r"(?:入口|根部|起始)?(?:半径|R)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 60.0)
        r2 = _extract_num(q, [r"(?:出口|梢部|末端)(?:半径|R)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 40.0)
        length = _extract_num(q, [r"(?:长|长度|高|展长)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 200.0)
        thick = _extract_num(q, [r"(?:加厚|厚度|壁厚)\s*[:：]?\s*(\d+(?:\.\d+)?)"], 2.5)
        return SurfaceBuildSpec(
            part_name=f"gen_loft_shell_{ts_suffix}",
            display_name="创成式变截面壳体",
            category="AI生成曲面",
            description=f"R{r1} → R{r2} mm、长 {length}mm 放样加厚 {thick}mm",
            surface_op="loft",
            sections=[
                SurfaceSectionSpec(name="Sec1", kind="circle", radius=r1, z_offset=0.0, num_points=16, closed=True),
                SurfaceSectionSpec(name="Sec2", kind="circle", radius=r2, z_offset=length, num_points=16, closed=True),
            ],
            solidify="thick_surface",
            thickness=thick,
            join_tolerance=0.05,
            rationale="离线解析：圆截面点 → 闭合样条 → 多截面放样 → 加厚实体。",
        )
