from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Awaitable, Callable

from langgraph.graph import END, StateGraph

from backend.agents.llm import DualLLMClient
from backend.agents.state import WingState
from backend.catia_mcp.client import CatiaMCPClient
from backend.config import load_settings, resolve_path
from backend.engineering.rule_checker import RuleChecker
from backend.engineering.schemas import PlanJSON, SolidBuildSpec, SurfaceBuildSpec
from backend.kg import EngineeringKG
from backend.knowledge import EngineeringRAG

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]


class WingAgentRunner:
    """Orchestrates the general-purpose WingMind LangGraph workflow across arbitrary parts & builders."""

    def __init__(
        self,
        mcp_client: CatiaMCPClient,
        emitter: EventEmitter,
        force_offline: bool = False,
    ) -> None:
        self.mcp = mcp_client
        self.emit = emitter
        self.llm = DualLLMClient(force_offline=force_offline)
        self.checker = RuleChecker()
        self.rag = EngineeringRAG()
        self.kg = EngineeringKG()
        self.settings = load_settings()
        self.catalog_path = resolve_path(self.settings["paths"]["catalog_path"])
        self.history_dir = resolve_path(self.settings["paths"]["history_dir"])
        self.history_dir.mkdir(parents=True, exist_ok=True)
        self.pending_runs: dict[str, WingState] = {}
        self.last_active_part: str = ""
        self.graph = self._build_graph()

    def load_catalog(self) -> dict[str, Any]:
        if self.catalog_path.exists():
            return json.loads(self.catalog_path.read_text(encoding="utf-8"))
        return {"parts": {}, "assembly_tree": {}}

    async def _node_status(self, run_id: str, node: str, status: str, detail: str = "") -> None:
        await self.emit(
            {
                "type": "node_state",
                "run_id": run_id,
                "node": node,
                "status": status,
                "detail": detail,
                "timestamp": datetime.now().strftime("%H:%M:%S"),
            }
        )

    async def _role_msg(
        self,
        run_id: str,
        role: str,
        name: str,
        avatar: str,
        content: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        await self.emit(
            {
                "type": "role_message",
                "run_id": run_id,
                "role": role,
                "name": name,
                "avatar": avatar,
                "content": content,
                "extra": extra or {},
                "timestamp": datetime.now().strftime("%H:%M:%S"),
            }
        )

    def _build_graph(self) -> Any:
        g = StateGraph(WingState)

        g.add_node("chief_router", self._chief_router)
        g.add_node("librarian_context", self._librarian_context)
        g.add_node("query_answer", self._query_answer)
        g.add_node("chief_plan", self._chief_plan)
        g.add_node("process_review", self._process_review)
        g.add_node("human_review", self._human_review)
        g.add_node("modeler_execute", self._modeler_execute)
        g.add_node("archivist_persist", self._archivist_persist)

        g.set_entry_point("chief_router")
        g.add_conditional_edges(
            "chief_router",
            self._route_after_chief,
            {
                "chat": "query_answer",
                "librarian": "librarian_context",
            },
        )
        g.add_conditional_edges(
            "librarian_context",
            self._route_after_librarian,
            {
                "query": "query_answer",
                "plan": "chief_plan",
                "rollback": "human_review",
            },
        )
        g.add_edge("query_answer", "archivist_persist")
        g.add_edge("chief_plan", "process_review")
        g.add_conditional_edges(
            "process_review",
            self._route_after_review,
            {
                "retry_plan": "chief_plan",
                "reject_stop": "archivist_persist",
                "human_review": "human_review",
            },
        )
        g.add_conditional_edges(
            "human_review",
            self._route_after_human,
            {
                "pause": END,
                "execute": "modeler_execute",
                "replan": "chief_plan",
                "cancel": "archivist_persist",
            },
        )
        g.add_conditional_edges(
            "modeler_execute",
            self._route_after_exec,
            {
                "retry_plan": "chief_plan",
                "done": "archivist_persist",
            },
        )
        g.add_edge("archivist_persist", END)
        return g.compile()

    async def start_run(self, user_query: str) -> WingState:
        self.settings = load_settings()
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
        init_state: WingState = {
            "run_id": run_id,
            "user_query": user_query,
            "intent": "",
            "target": {},
            "model_snapshot": {},
            "rag_knowledge": [],
            "kg_cases": {},
            "kg_hit_nodes": [],
            "constraints": {},
            "plan": {},
            "reviews": {},
            "errors": [],
            "iteration": 0,
            "max_retries": int(self.settings.get("agent", {}).get("max_retries", 3)),
            "require_human_approval": bool(
                self.settings.get("agent", {}).get("require_human_approval", True)
            ),
            "human_decision": {},
            "awaiting_approval": False,
            "exec_result": {},
            "evaluation": {},
            "version_id": "",
            "artifacts": {},
            "answer": "",
            "llm_mode": self.llm.active_mode(),
            "history": [],
        }
        await self.emit({"type": "run_started", "run_id": run_id, "user_query": user_query})
        final_state = await self.graph.ainvoke(init_state)
        if final_state.get("awaiting_approval"):
            self.pending_runs[run_id] = final_state
        else:
            await self.emit({"type": "run_finished", "run_id": run_id, "state": _public_state(final_state)})
        return final_state

    async def resume_run(
        self,
        run_id: str,
        action: str,
        feedback: str = "",
    ) -> WingState:
        state = self.pending_runs.pop(run_id, None)
        if state is None:
            raise KeyError(f"No pending run found for id: {run_id}")

        state["awaiting_approval"] = False
        if action == "approve":
            state["human_decision"] = {"approved": True, "action": "approve", "feedback": feedback}
            await self._node_status(run_id, "human_review", "done", "人工确认通过")
            await self._role_msg(run_id, "human", "设计工程师", "👤", "确认执行该方案，交由 CATIA 建模师执行。")
            exec_delta = await self._modeler_execute(state)
            state.update(exec_delta)
            persist_delta = await self._archivist_persist(state)
            state.update(persist_delta)
        elif action == "apply_suggestion":
            review = state.get("reviews", {}).get("process", {})
            plan_dict = dict(state.get("plan", {}))
            suggestions = {
                iss["parameter"]: iss["suggestion"]
                for iss in review.get("issues", [])
                if iss.get("suggestion") is not None
            }
            if plan_dict.get("intent") == "modify":
                new_ops = []
                for op in plan_dict.get("operations", []):
                    op_copy = dict(op)
                    if op_copy.get("name") in suggestions:
                        val_copy = dict(op_copy.get("value") or {})
                        val_copy["v"] = suggestions[op_copy["name"]]
                        val_copy["source"] = "rule_suggestion"
                        op_copy["value"] = val_copy
                        op_copy["user_explicit"] = False
                    new_ops.append(op_copy)
                plan_dict["operations"] = new_ops
                plan_dict["rationale"] = "已采用工艺审查官建议的合规数值。"
            state["plan"] = plan_dict
            state["errors"] = []
            state["human_decision"] = {"approved": True, "action": "apply_suggestion"}
            await self._role_msg(run_id, "human", "设计工程师", "👤", f"采纳工艺建议值 {suggestions}，继续执行。")
            rev_delta = await self._process_review(state)
            state.update(rev_delta)
            if state.get("reviews", {}).get("process", {}).get("passed"):
                exec_delta = await self._modeler_execute(state)
                state.update(exec_delta)
            persist_delta = await self._archivist_persist(state)
            state.update(persist_delta)
        else:
            state["human_decision"] = {"approved": False, "action": "reject", "feedback": feedback}
            await self._node_status(run_id, "human_review", "rejected", feedback or "人工驳回")
            await self._role_msg(run_id, "human", "设计工程师", "👤", f"暂不执行：{feedback or '已取消'}。")
            state["answer"] = f"已根据人工意见取消本次操作。{feedback}"
            persist_delta = await self._archivist_persist(state)
            state.update(persist_delta)

        await self.emit({"type": "run_finished", "run_id": run_id, "state": _public_state(state)})
        return state

    # ---- Graph Nodes ----

    async def _chief_router(self, state: WingState) -> dict[str, Any]:
        run_id = state["run_id"]
        await self._node_status(run_id, "chief_router", "active", "正在解析自然语言需求…")

        catalog = self.load_catalog()
        available_parts = list(catalog.get("parts", {}).keys())
        all_maps = self.checker.load_all_param_maps()
        disp_map = {k: v.get("display_name", k) for k, v in all_maps.items()}

        routed = self.llm.route_intent(
            state["user_query"],
            available_parts,
            active_part=self.last_active_part,
            part_display_names=disp_map,
        )
        intent = routed.get("intent", "query")
        part = routed.get("part", "")
        if part and part != "wing_iyi":
            self.last_active_part = part
        rationale = routed.get("rationale", "")
        mode = routed.get("mode", self.llm.active_mode())

        await self._role_msg(
            run_id,
            "chief",
            "总设计师 Chief",
            "🧑‍✈️",
            f"意图：`{intent}`" + (f" ｜ 目标：`{part}`" if part else "") + f"\n{rationale}",
            {"mode": mode},
        )
        await self._node_status(run_id, "chief_router", "done", f"{intent}" + (f" -> {part}" if part else ""))
        return {
            "intent": intent,
            "target": {"part": part, "query_focus": routed.get("query_focus", "")},
            "llm_mode": mode,
        }

    def _route_after_chief(self, state: WingState) -> str:
        intent = state.get("intent", "query")
        if intent == "chat":
            return "chat"
        return "librarian"

    async def _librarian_context(self, state: WingState) -> dict[str, Any]:
        run_id = state["run_id"]
        part_name = state.get("target", {}).get("part", "")
        await self._node_status(run_id, "librarian_context", "active", f"读取 {part_name or '工作区'} 档案与实时参数…")

        catalog = self.load_catalog()
        parts_dict = catalog.get("parts", {})
        param_map = self.checker.load_param_map(part_name) if part_name and part_name != "wing_iyi" else None
        rules = self.checker.load_rules()

        live_params: list[dict[str, Any]] = []
        live_measure: dict[str, Any] = {}
        preview_url = ""

        if part_name and part_name != "wing_iyi" and part_name in parts_dict:
            preview_url = parts_dict[part_name].get("preview_url", "")
            live_measure = parts_dict[part_name].get("measure", {})
            live_params = parts_dict[part_name].get("parameters", [])
            try:
                status = await self.mcp.call_tool("get_status", {})
                if status.get("connected"):
                    curated = (param_map or {}).get("parameters", [])
                    if curated:
                        updated_by_short: dict[str, Any] = {}
                        for cp in curated:
                            cname = cp.get("catia_name", "")
                            if not cname:
                                continue
                            gp = await self.mcp.call_tool(
                                "get_parameter",
                                {"part_name": part_name, "param_name": cname},
                            )
                            if gp.get("ok"):
                                updated_by_short[cname] = gp.get("value")
                        if updated_by_short:
                            live_params = [
                                {"short_name": k, "full_name": k, "value": v}
                                for k, v in updated_by_short.items()
                            ]
                    else:
                        lp = await self.mcp.call_tool("list_parameters", {"part_name": part_name, "numeric_only": True})
                        if lp.get("ok"):
                            live_params = lp.get("parameters", live_params)
                    mp = await self.mcp.call_tool("measure_part", {"part_name": part_name})
                    if mp.get("ok"):
                        live_measure = mp.get("measure", live_measure)
            except Exception:
                pass

        current_values: dict[str, Any] = {}
        if param_map:
            by_catia = {p["catia_name"]: p for p in param_map.get("parameters", [])}
            for lp_item in live_params:
                sname_catia = lp_item.get("short_name") or lp_item.get("full_name")
                if sname_catia in by_catia:
                    sem = by_catia[sname_catia]["semantic_name"]
                    current_values[sem] = lp_item.get("value")

        editable_count = len([p for p in (param_map or {}).get("parameters", []) if p.get("editable")])

        # ---- RAG + KG Retrieval ----
        rag_hits = self.rag.search(state["user_query"], top_k=4)
        rag_constraints = self.rag.extract_constraints(rag_hits)
        kg_ctx = self.kg.query_context(
            part_name=part_name,
            query=state["user_query"],
            intent=state.get("intent", ""),
        )
        hit_node_ids = kg_ctx.get("hit_node_ids", [])

        await self.emit(
            {
                "type": "knowledge_hits",
                "run_id": run_id,
                "query": state["user_query"],
                "part": part_name,
                "rag_hits": rag_hits,
                "kg_context": kg_ctx,
                "hit_node_ids": hit_node_ids,
            }
        )

        rag_sources = "、".join(f"[{h['source']}]" for h in rag_hits[:3]) or "无"
        adj_cnt = len(kg_ctx.get("adjacent_parts", []))
        warn_list = kg_ctx.get("failure_warnings", [])
        succ_list = kg_ctx.get("similar_success_cases", [])

        msg_lines = []
        if part_name and part_name != "wing_iyi":
            msg_lines.append(
                f"已加载 `{part_name}` 档案：白名单可调参数 {editable_count} 个，工艺规则 {len(rules)} 条。"
            )
        else:
            msg_lines.append(
                f"已加载工作区模型目录（{len(parts_dict)} 个零件）并检索工程知识大脑。"
            )
        msg_lines.append(f"• RAG 命中规范 {len(rag_hits)} 条：{rag_sources}")
        msg_lines.append(
            f"• 知识图谱命中节点 {len(hit_node_ids)} 个（相邻件 {adj_cnt}，相似成功案例 {len(succ_list)}，避坑案例 {len(warn_list)}）"
        )
        if warn_list:
            w0 = warn_list[0]
            msg_lines.append(
                f"⚠️ **历史避坑提示**：{w0.get('root_cause') or w0.get('summary')}（{w0.get('suggestion', '')}）"
            )

        await self._role_msg(
            run_id,
            "librarian",
            "知识专家 Librarian",
            "📚",
            "\n".join(msg_lines),
            {"rag_hits": rag_hits, "kg_hit_nodes": hit_node_ids},
        )
        await self._node_status(
            run_id,
            "librarian_context",
            "done",
            f"RAG {len(rag_hits)} · KG {len(hit_node_ids)} 节点",
        )

        snapshot = {
            "part_name": part_name,
            "preview_url": preview_url or catalog.get("assembly_preview_url", ""),
            "measure": live_measure,
            "live_params": live_params,
            "current_semantic_values": current_values,
            "param_map": param_map or {},
            "rules": rules,
        }
        artifacts = dict(state.get("artifacts", {}))
        pre_rel = snapshot["preview_url"].lstrip("/") if snapshot["preview_url"] else ""
        if pre_rel:
            pre_abs = resolve_path(pre_rel)
            if pre_abs.exists():
                artifacts["before_screenshot_path"] = str(pre_abs)
        return {
            "model_snapshot": snapshot,
            "artifacts": artifacts,
            "rag_knowledge": rag_hits,
            "kg_cases": kg_ctx,
            "kg_hit_nodes": hit_node_ids,
            "constraints": rag_constraints,
        }

    def _route_after_librarian(self, state: WingState) -> str:
        intent = state.get("intent", "query")
        if intent == "rollback":
            return "rollback"
        if intent in ("modify", "create_solid", "create_surface"):
            return "plan"
        return "query"

    async def _query_answer(self, state: WingState) -> dict[str, Any]:
        run_id = state["run_id"]
        await self._node_status(run_id, "query_answer", "active", "整理查询结果…")

        intent = state.get("intent", "query")
        if intent == "chat":
            ans = (
                "你好！我是 **WingMind · 翼智** 通用三维 CAD 智能体设计系统。\n"
                "支持：① 用自然语言从零生成实体零件或创成式曲面；② 导入任意外部 `.CATPart` 模型；"
                "③ 对已有零件进行参数查询、合规修改与版本回滚。"
            )
            await self._role_msg(run_id, "chief", "总设计师 Chief", "🧑‍✈️", ans)
            await self._node_status(run_id, "query_answer", "done", "对话完成")
            return {"answer": ans}

        catalog = self.load_catalog()
        snap = state.get("model_snapshot", {})
        raw_part = str((state.get("target") or {}).get("part", "")).strip()
        part_name = snap.get("part_name") or raw_part
        rag_hits = state.get("rag_knowledge") or []
        kg_ctx = state.get("kg_cases") or {}
        q_txt = state.get("user_query", "")

        is_kb_query = not raw_part and any(
            k in q_txt.lower()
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
                "加厚",
                "根因",
                "失败",
                "案例",
                "材料",
                "工程图",
                "壁厚",
                "规则",
                "知识",
                "图谱",
            )
        )

        if is_kb_query and rag_hits:
            lines = ["**📚 工程规范库 & 知识图谱检索答复：**", ""]
            for idx, h in enumerate(rag_hits[:4], 1):
                lines.append(
                    f"{idx}. **{h['title']}** （出处：`{h['source']}`，匹配度 `{h['score']}`）"
                )
                snippet = h["content"].replace("\n", " ")[:220]
                lines.append(f"   {snippet}")
            warns = kg_ctx.get("failure_warnings") or []
            if warns:
                lines.append("")
                lines.append("**⚠️ 知识图谱历史避坑案例：**")
                for w in warns[:2]:
                    lines.append(
                        f"- `{w['part_name']}`：{w['summary']}"
                        + (f" → 建议：{w['suggestion']}" if w.get("suggestion") else "")
                    )
            ans = "\n".join(lines)
        elif not part_name or part_name == "wing_iyi":
            parts = catalog.get("parts", {})
            lines = [f"当前工作区共包含 **{len(parts)}** 个零件："]
            for pstem, info in parts.items():
                m = info.get("measure", {})
                pmap = self.checker.load_param_map(pstem)
                ed_n = len([x for x in (pmap or {}).get("parameters", []) if x.get("editable")])
                src_tag = info.get("source_group", "example")
                lines.append(
                    f"- `{pstem}` [{src_tag}]（可调参数 {ed_n}，"
                    f"体积 {m.get('volume_cm3', 0)} cm³，估算质量 {m.get('mass_g', 0)} g）"
                )
            ans = "\n".join(lines)
        else:
            pmap = snap.get("param_map") or {}
            meas = snap.get("measure") or {}
            cur_sem = snap.get("current_semantic_values") or {}
            lines = [
                f"**零件 `{part_name}`**（体积 `{meas.get('volume_cm3', 0)} cm³`，"
                f"估算质量 `{meas.get('mass_g', 0)} g`，表面积 `{meas.get('area_cm2', 0)} cm²`）",
                "",
                "**白名单可调参数：**",
            ]
            editable = [p for p in pmap.get("parameters", []) if p.get("editable")]
            if editable:
                for p in editable:
                    sname = p["semantic_name"]
                    val = cur_sem.get(sname, p.get("default_value"))
                    lines.append(
                        f"- **{p.get('display_name', sname)}** (`{sname}`): 当前 `{val} {p.get('unit', '')}`，"
                        f"允许范围 `[{p.get('min_val')}, {p.get('max_val')}]`，CATIA 路径 `{p.get('catia_name')}`"
                    )
            else:
                lines.append("- 当前尚未在白名单中开放可调参数（可在「模型中心」勾选开放）。")

            adj = kg_ctx.get("adjacent_parts") or []
            if adj:
                adj_txt = "、".join(f"`{a['part_name']}`({a['display_name']})" for a in adj)
                lines.extend(["", f"**🕸️ 图谱相邻耦合零件：** {adj_txt}"])
            if rag_hits:
                lines.extend(["", "**📚 相关工程规范出处：**"])
                for h in rag_hits[:2]:
                    lines.append(f"- `{h['source']}`：{h['title']}（匹配度 `{h['score']}`）")
            warns = kg_ctx.get("failure_warnings") or []
            if warns:
                lines.extend(["", "**⚠️ 图谱历史避坑记录：**"])
                for w in warns[:2]:
                    lines.append(f"- {w['summary']}")
            ans = "\n".join(lines)

        await self._role_msg(run_id, "librarian", "知识专家 Librarian", "📚", ans)
        await self._node_status(run_id, "query_answer", "done", "查询完成")
        return {"answer": ans}

    async def _chief_plan(self, state: WingState) -> dict[str, Any]:
        run_id = state["run_id"]
        intent = state.get("intent", "modify")
        iteration = int(state.get("iteration", 0))
        await self._node_status(run_id, "chief_plan", "active", f"生成第 {iteration + 1} 轮方案 JSON…")

        errors = state.get("errors") or []
        rag_knowledge = state.get("rag_knowledge") or []
        kg_cases = state.get("kg_cases") or {}

        if intent == "create_solid":
            spec = self.llm.generate_solid_spec(
                state["user_query"],
                errors=errors,
                iteration=iteration,
                rag_knowledge=rag_knowledge,
                kg_cases=kg_cases,
            )
            plan_dict = {
                "intent": "create_solid",
                "part": spec.part_name,
                "spec": spec.model_dump(),
                "operations": [],
                "rationale": spec.rationale,
            }
            steps_txt = " → ".join(f"{s.op}({s.name})" for s in spec.steps)
            await self._role_msg(
                run_id,
                "chief",
                "总设计师 Chief",
                "🧑‍✈️",
                f"已生成实体建模方案 `{spec.display_name}` (`{spec.part_name}`)：\n特征链：{steps_txt}\n{spec.description}",
                {"plan": plan_dict},
            )
            await self._node_status(run_id, "chief_plan", "done", f"实体方案 ({len(spec.steps)} 步)")
            return {"plan": plan_dict, "target": {"part": spec.part_name}}

        if intent == "create_surface":
            spec = self.llm.generate_surface_spec(
                state["user_query"],
                errors=errors,
                iteration=iteration,
                rag_knowledge=rag_knowledge,
                kg_cases=kg_cases,
            )
            plan_dict = {
                "intent": "create_surface",
                "part": spec.part_name,
                "spec": spec.model_dump(),
                "operations": [],
                "rationale": spec.rationale,
            }
            await self._role_msg(
                run_id,
                "chief",
                "总设计师 Chief",
                "🧑‍✈️",
                f"已生成创成式曲面方案 `{spec.display_name}` (`{spec.part_name}`)：\n"
                + (spec.description if spec.solidify == "none" else
                   f"截面数：{len(spec.sections)} ｜ 曲面：{spec.surface_op} ｜ 实体化：{spec.solidify} ({spec.thickness}mm)\n{spec.description}"),
                {"plan": plan_dict},
            )
            await self._node_status(run_id, "chief_plan", "done", f"曲面方案 ({spec.surface_op})")
            return {"plan": plan_dict, "target": {"part": spec.part_name}}

        # Modify existing part
        snap = state.get("model_snapshot", {})
        part_name = snap.get("part_name") or state.get("target", {}).get("part", "")
        param_map = snap.get("param_map") or {}
        current_values = snap.get("current_semantic_values") or {}
        rules = snap.get("rules") or []

        plan = self.llm.generate_plan(
            user_query=state["user_query"],
            part_name=part_name,
            param_map=param_map,
            current_values=current_values,
            rules=rules,
            errors=errors,
            iteration=iteration,
            rag_knowledge=rag_knowledge,
            kg_cases=kg_cases,
        )
        plan_dict = plan.model_dump()
        ops_summary = ", ".join(
            f"{op.name}={op.value.v}{op.value.unit} (来源:{op.value.source})"
            for op in plan.operations
            if op.value is not None
        ) or "无有效操作"

        await self._role_msg(
            run_id,
            "chief",
            "总设计师 Chief",
            "🧑‍✈️",
            f"第 {iteration + 1} 轮方案已生成：{ops_summary}\n依据：{plan.rationale}",
            {"plan": plan_dict},
        )
        await self._node_status(run_id, "chief_plan", "done", f"第 {iteration + 1} 轮方案")
        return {"plan": plan_dict}

    async def _process_review(self, state: WingState) -> dict[str, Any]:
        run_id = state["run_id"]
        await self._node_status(run_id, "process_review", "active", "执行确定性工艺规则校验…")

        plan_dict = state.get("plan", {})
        p_intent = plan_dict.get("intent", state.get("intent", "modify"))

        if p_intent == "create_solid":
            spec = SolidBuildSpec.model_validate(plan_dict["spec"])
            review = self.checker.check_solid_spec(spec)
        elif p_intent == "create_surface":
            spec = SurfaceBuildSpec.model_validate(plan_dict["spec"])
            review = self.checker.check_surface_spec(spec)
        else:
            if not plan_dict.get("operations"):
                review_dict = {
                    "passed": False,
                    "passed_count": 0,
                    "total_count": 1,
                    "issues": [
                        {
                            "rule_id": "SYS-PLAN-01",
                            "parameter": "-",
                            "current": None,
                            "allowed": "至少 1 条白名单参数操作",
                            "message": "未能从指令中解析出可执行的白名单参数修改项，请明确参数名称和目标数值。",
                            "suggestion": None,
                            "user_explicit": True,
                        }
                    ],
                }
                await self.emit({"type": "review_card", "run_id": run_id, "review": review_dict, "plan": plan_dict})
                await self._role_msg(run_id, "process", "工艺审查官 Process", "🛠️", "❌ 未解析出可调参数修改项。")
                await self._node_status(run_id, "process_review", "rejected", "未解析出操作")
                return {
                    "reviews": {"process": review_dict},
                    "errors": [review_dict["issues"][0]["message"]],
                    "answer": review_dict["issues"][0]["message"],
                }
            plan = PlanJSON.model_validate(plan_dict)
            current_values = state.get("model_snapshot", {}).get("current_semantic_values", {})
            review = self.checker.check_plan(plan, current_values=current_values)

        review_dict = review.model_dump()
        await self.emit({"type": "review_card", "run_id": run_id, "review": review_dict, "plan": plan_dict})

        if review.passed:
            await self._role_msg(
                run_id,
                "process",
                "工艺审查官 Process",
                "🛠️",
                f"✅ 工艺校验通过（{review.passed_count}/{review.total_count} 项规则全部满足）。",
                {"review": review_dict},
            )
            await self._node_status(run_id, "process_review", "done", f"通过 {review.passed_count}/{review.total_count}")
            return {"reviews": {"process": review_dict}, "errors": []}

        err_msgs = [iss.message for iss in review.issues]
        await self._role_msg(
            run_id,
            "process",
            "工艺审查官 Process",
            "🛠️",
            "❌ 工艺规则拦截：\n" + "\n".join(f"- {m}" for m in err_msgs),
            {"review": review_dict},
        )
        await self._node_status(run_id, "process_review", "rejected", f"拦截 {len(err_msgs)} 项违规")
        return {
            "reviews": {"process": review_dict},
            "errors": err_msgs,
            "iteration": int(state.get("iteration", 0)) + 1,
            "answer": "工艺审查未通过，已拦截执行：\n" + "\n".join(err_msgs),
        }

    def _route_after_review(self, state: WingState) -> str:
        review = state.get("reviews", {}).get("process", {})
        if review.get("passed"):
            return "human_review"
        issues = review.get("issues", [])
        if any(iss.get("user_explicit") for iss in issues):
            return "reject_stop"
        if int(state.get("iteration", 0)) < int(state.get("max_retries", 3)):
            return "retry_plan"
        return "reject_stop"

    async def _human_review(self, state: WingState) -> dict[str, Any]:
        run_id = state["run_id"]
        if state.get("intent") == "rollback":
            part_name = state.get("target", {}).get("part", "") or self.last_active_part
            plan_dict = {
                "intent": "rollback",
                "part": part_name,
                "operations": [{"op": "rollback", "name": "previous_version", "value": None}],
                "checks": ["rebuild_ok"],
                "rationale": f"将 `{part_name}` 回滚至上一保存版本。",
            }
            state = dict(state)
            state["plan"] = plan_dict
        else:
            plan_dict = state.get("plan", {})

        if not state.get("require_human_approval", True):
            await self._node_status(run_id, "human_review", "done", "自动通过（已关闭人工确认）")
            return {"plan": plan_dict, "human_decision": {"approved": True, "auto": True}, "awaiting_approval": False}

        await self._node_status(run_id, "human_review", "active", "等待工程师确认执行…")
        await self.emit(
            {
                "type": "awaiting_approval",
                "run_id": run_id,
                "plan": plan_dict,
                "review": state.get("reviews", {}).get("process", {}),
            }
        )
        return {"plan": plan_dict, "awaiting_approval": True}

    def _route_after_human(self, state: WingState) -> str:
        if state.get("awaiting_approval"):
            return "pause"
        dec = state.get("human_decision", {})
        if dec.get("approved"):
            return "execute"
        if dec.get("action") == "replan":
            return "replan"
        return "cancel"

    async def _modeler_execute(self, state: WingState) -> dict[str, Any]:
        run_id = state["run_id"]
        await self._node_status(run_id, "modeler_execute", "active", "通过 PyCatia MCP Server 执行…")

        plan_dict = state.get("plan", {})
        p_intent = plan_dict.get("intent", state.get("intent", "modify"))
        part_name = plan_dict.get("part") or state.get("target", {}).get("part", "")

        if p_intent == "create_solid":
            res = await self.mcp.call_tool("create_solid_part", {"spec": plan_dict["spec"]})
            if not res.get("ok"):
                err = res.get("error", "实体生成失败")
                await self._role_msg(run_id, "modeler", "CATIA 建模师 Modeler", "🤖", f"❌ {err}")
                await self._node_status(run_id, "modeler_execute", "rejected", "生成失败")
                return {"exec_result": res, "errors": [err], "answer": err}

            self.last_active_part = res["part_name"]
            meas = res.get("measure", {})
            feats = res.get("features_created", [])
            feats_txt = " → ".join(f"{f['op']}:{f['name']}" for f in feats)
            ans = (
                f"✅ **已通过 PyCatia 在 CATIA 中生成参数化实体零件 `{res['part_name']}`**\n"
                f"- 特征链：`{feats_txt}`\n"
                f"- 实测体积：`{meas.get('volume_cm3')} cm³` ｜ 估算质量：`{meas.get('mass_g')} g`\n"
                f"- 已自动生成白名单可调参数 `{res.get('editable_count', 0)}` 个，可直接继续用自然语言改参。"
            )
            artifacts = dict(state.get("artifacts", {}))
            if res.get("screenshot_path"):
                artifacts["after_screenshot_path"] = res["screenshot_path"]
            await self.emit({"type": "exec_result", "run_id": run_id, "exec_result": res, "artifacts": artifacts})
            await self._role_msg(run_id, "modeler", "CATIA 建模师 Modeler", "🤖", ans, {"exec_result": res})
            await self._node_status(run_id, "modeler_execute", "done", f"已生成 {res['part_name']}")
            return {"exec_result": res, "version_id": "v000", "artifacts": artifacts, "answer": ans}

        if p_intent == "create_surface":
            res = await self.mcp.call_tool("create_gsd_surface_part", {"spec": plan_dict["spec"]})
            if not res.get("ok"):
                err = res.get("error", "曲面生成失败")
                await self._role_msg(run_id, "modeler", "CATIA 建模师 Modeler", "🤖", f"❌ {err}")
                await self._node_status(run_id, "modeler_execute", "rejected", "曲面失败")
                return {
                    "exec_result": res,
                    "errors": [err],
                    "iteration": int(state.get("iteration", 0)) + 1,
                    "answer": err,
                }

            self.last_active_part = res["part_name"]
            meas = res.get("measure", {})
            ch = res.get("chain_summary", {})
            ans = (
                f"✅ **已通过 PyCatia GSD 五层对象链生成曲面零件 `{res['part_name']}`**\n"
                f"- 构造链：`空间点({ch.get('points_count')}) → 样条曲线({ch.get('curves_count')}) → {ch.get('surface_op')} → {ch.get('solidify')}`\n"
                f"- 实测体积：`{meas.get('volume_cm3')} cm³` ｜ 估算质量：`{meas.get('mass_g')} g`\n"
                f"- 已自动归档至模型中心，后续可直接用自然语言调整加厚厚度。"
            )
            if ch.get("solidify") == "surface_only":
                ans = (f"已在CATIA中生成曲面 {res['part_name']}，并保存到模型中心。\n"
                       f"{ch['points_count']}个空间点，{ch['curves_count']}条截面曲线。"
                       "曲面未加厚，不计算实体质量。")
            artifacts = dict(state.get("artifacts", {}))
            if res.get("screenshot_path"):
                artifacts["after_screenshot_path"] = res["screenshot_path"]
            await self.emit({"type": "exec_result", "run_id": run_id, "exec_result": res, "artifacts": artifacts})
            await self._role_msg(run_id, "modeler", "CATIA 建模师 Modeler", "🤖", ans, {"exec_result": res})
            await self._node_status(run_id, "modeler_execute", "done", f"已生成 {res['part_name']}")
            return {"exec_result": res, "version_id": "v000", "artifacts": artifacts, "answer": ans}

        if p_intent == "rollback":
            res = await self.mcp.call_tool("rollback_version", {"part_name": part_name})
            if res.get("ok"):
                self.last_active_part = res.get("part_name", part_name)
                msg = f"✅ `{part_name}` 已回滚至版本 `{res.get('rolled_back_to')}`。"
                artifacts = dict(state.get("artifacts", {}))
                if res.get("screenshot_path"):
                    artifacts["after_screenshot_path"] = res["screenshot_path"]
                await self.emit({"type": "exec_result", "run_id": run_id, "exec_result": res, "artifacts": artifacts})
                await self._role_msg(run_id, "modeler", "CATIA 建模师 Modeler", "🤖", msg, {"exec_result": res})
                await self._node_status(run_id, "modeler_execute", "done", f"回滚至 {res.get('rolled_back_to')}")
                return {"exec_result": res, "version_id": res.get("rolled_back_to", ""), "artifacts": artifacts, "answer": msg}
            err = res.get("error", "回滚失败")
            await self._role_msg(run_id, "modeler", "CATIA 建模师 Modeler", "🤖", f"❌ {err}")
            await self._node_status(run_id, "modeler_execute", "rejected", err)
            return {"exec_result": res, "errors": [err], "answer": err}

        # Modify existing part
        param_map = self.checker.load_param_map(part_name) or {}
        by_sem = {p["semantic_name"]: p for p in param_map.get("parameters", []) if p.get("semantic_name")}

        updates: dict[str, float | int] = {}
        sem_map_used: dict[str, dict[str, Any]] = {}
        for op in plan_dict.get("operations", []):
            if op.get("op") != "set_parameter" or not op.get("value"):
                continue
            entry = by_sem.get(op["name"])
            catia_name = entry["catia_name"] if entry else op["name"]
            updates[catia_name] = op["value"]["v"]
            sem_map_used[catia_name] = {
                "semantic_name": op["name"],
                "display_name": entry.get("display_name", op["name"]) if entry else op["name"],
                "unit": entry.get("unit", op["value"].get("unit", "")) if entry else op["value"].get("unit", ""),
            }

        res = await self.mcp.call_tool(
            "set_parameters",
            {"part_name": part_name, "updates": updates, "reason": state.get("user_query", "")},
        )

        if not res.get("ok"):
            err = res.get("error", "CATIA 执行失败")
            await self._role_msg(run_id, "modeler", "CATIA 建模师 Modeler", "🤖", f"❌ CATIA 重建失败，已自动回滚：{err}")
            await self._node_status(run_id, "modeler_execute", "rejected", "重建失败已回滚")
            return {
                "exec_result": res,
                "errors": [err],
                "iteration": int(state.get("iteration", 0)) + 1,
                "answer": f"CATIA 执行失败并已自动回滚：{err}",
            }

        self.last_active_part = res.get("part_name", part_name)
        enriched_changes = {}
        for catia_k, ch in res.get("changes", {}).items():
            info = sem_map_used.get(catia_k, {})
            enriched_changes[info.get("semantic_name", catia_k)] = {
                "display_name": info.get("display_name", catia_k),
                "catia_name": catia_k,
                "unit": info.get("unit", ""),
                "before": ch.get("before"),
                "after": ch.get("after"),
            }
        res["semantic_changes"] = enriched_changes

        artifacts = dict(state.get("artifacts", {}))
        if res.get("before_screenshot_path"):
            artifacts["before_screenshot_path"] = res["before_screenshot_path"]
        if res.get("screenshot_path"):
            artifacts["after_screenshot_path"] = res["screenshot_path"]

        summary_lines = [
            f"✅ **`{part_name}` 已在 CATIA 中成功更新并保存为版本 `{res.get('version_id')}`**",
            f"- 体积变化：`{res.get('measure_before', {}).get('volume_cm3')} → {res.get('measure_after', {}).get('volume_cm3')} cm³`（Δ `{res.get('volume_delta_cm3')} cm³`）",
            f"- 估算质量变化：`{res.get('measure_before', {}).get('mass_g')} → {res.get('measure_after', {}).get('mass_g')} g`（Δ `{res.get('mass_delta_g')} g`）",
        ]
        for sname, ch in enriched_changes.items():
            summary_lines.append(
                f"- {ch['display_name']} (`{sname}`): `{ch['before']} → {ch['after']} {ch['unit']}`"
            )
        ans = "\n".join(summary_lines)

        await self.emit({"type": "exec_result", "run_id": run_id, "exec_result": res, "artifacts": artifacts})
        await self._role_msg(run_id, "modeler", "CATIA 建模师 Modeler", "🤖", ans, {"exec_result": res})
        await self._node_status(run_id, "modeler_execute", "done", f"已保存 {res.get('version_id')}")
        return {
            "exec_result": res,
            "version_id": res.get("version_id", ""),
            "artifacts": artifacts,
            "answer": ans,
        }

    def _route_after_exec(self, state: WingState) -> str:
        exec_res = state.get("exec_result", {})
        if exec_res.get("ok"):
            return "done"
        if int(state.get("iteration", 0)) < int(state.get("max_retries", 3)):
            return "retry_plan"
        return "done"

    async def _archivist_persist(self, state: WingState) -> dict[str, Any]:
        run_id = state["run_id"]
        await self._node_status(run_id, "archivist_persist", "active", "归档记录并回写知识图谱…")
        record = _public_state(state)
        record["saved_at"] = datetime.now().isoformat(timespec="seconds")
        out = self.history_dir / f"{run_id}.json"
        out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

        exec_res = state.get("exec_result") or {}
        if exec_res.get("ok") and exec_res.get("builder") in ("solid", "gsd_surface"):
            new_pname = str(exec_res.get("part_name", ""))
            if new_pname:
                self.kg.sync_part(
                    part_name=new_pname,
                    display_name=str((state.get("plan") or {}).get("spec", {}).get("display_name", new_pname)),
                    category=str((state.get("plan") or {}).get("spec", {}).get("category", "AI生成")),
                    parameters=exec_res.get("param_map") or [],
                    measure=exec_res.get("measure") or {},
                )
                self.rag.ensure_indexed()

        case_rec = self.kg.record_run_case(state)
        if case_rec is not None:
            await self.emit(
                {
                    "type": "kg_updated",
                    "run_id": run_id,
                    "case": case_rec,
                    "kg_stats": self.kg.stats(),
                }
            )
            kg_note = f"案例已写入知识图谱（`{case_rec['status']}`）。"
        else:
            kg_note = ""

        await self._role_msg(
            run_id,
            "archivist",
            "档案员 Archivist",
            "🗃️",
            f"运行记录已归档至 `{out.name}`。{kg_note}",
        )
        await self._node_status(run_id, "archivist_persist", "done", "已归档")
        return {}


def _public_state(state: WingState) -> dict[str, Any]:
    rag_brief = [
        {"title": h.get("title", ""), "source": h.get("source", ""), "score": h.get("score", 0)}
        for h in (state.get("rag_knowledge") or [])[:4]
    ]
    return {
        "run_id": state.get("run_id", ""),
        "user_query": state.get("user_query", ""),
        "intent": state.get("intent", ""),
        "target": state.get("target", {}),
        "plan": state.get("plan", {}),
        "reviews": state.get("reviews", {}),
        "errors": state.get("errors", []),
        "iteration": state.get("iteration", 0),
        "exec_result": state.get("exec_result", {}),
        "version_id": state.get("version_id", ""),
        "artifacts": state.get("artifacts", {}),
        "rag_knowledge": rag_brief,
        "kg_hit_nodes": state.get("kg_hit_nodes", []),
        "answer": state.get("answer", ""),
        "llm_mode": state.get("llm_mode", "offline_demo"),
    }
