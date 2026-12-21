from __future__ import annotations

import fnmatch
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import networkx as nx
import yaml

from backend.config import load_settings, resolve_path

_ADJACENCY_PAIRS: list[tuple[str, str]] = [
    ("wing_loft_taper", "tank_skin"),
    ("wing_loft_taper", "aileron_skin"),
    ("wing_loft_taper", "LE"),
    ("wing_loft_taper", "TE"),
    ("aileron_rib", "aileron_skin"),
    ("aileron_rib", "beams_aileron"),
    ("aileron_rib", "aileron_pin"),
    ("gear_rib", "rib_beams"),
    ("gear_rib", "gear_door"),
    ("gear_rib", "oleo_hinge"),
    ("gear_rib", "tank_skin"),
    ("gear_rib", "gear_pin"),
    ("bomb_rib", "bomb"),
    ("bomb_rib", "rib_beams"),
    ("bomb_rib", "tank_skin"),
    ("hydra_rib", "hydra_hinge"),
    ("hydra_rib", "hydra_strut"),
    ("hydra_rib", "rib_beams"),
    ("oleo_hinge", "oleo_strut"),
    ("oleo_strut", "wheel"),
    ("gun", "gun_fastener"),
]


class EngineeringKG:
    """Persistent NetworkX + JSON Engineering Knowledge Graph (with self-learning case memory)."""

    def __init__(
        self,
        kg_path: Path | None = None,
        catalog_path: Path | None = None,
        param_map_dir: Path | None = None,
        rules_path: Path | None = None,
    ) -> None:
        settings = load_settings()
        paths = settings.get("paths", {})
        self.kg_path = kg_path or resolve_path(paths.get("kg_path", "workspace/kg/wingmind_kg.json"))
        self.catalog_path = catalog_path or resolve_path(
            paths.get("catalog_path", "workspace/catalog/model_catalog.json")
        )
        self.param_map_dir = param_map_dir or resolve_path(paths.get("param_map_dir", "config/param_map"))
        self.rules_path = rules_path or resolve_path(paths.get("rules_path", "config/rules/rules.yaml"))

        self.kg_path.parent.mkdir(parents=True, exist_ok=True)
        self.graph: nx.DiGraph = nx.DiGraph()
        self.load()
        self.ensure_seeded()

    def load(self) -> None:
        if not self.kg_path.exists():
            self.graph = nx.DiGraph()
            return
        try:
            raw = json.loads(self.kg_path.read_text(encoding="utf-8"))
            if "links" in raw:
                self.graph = nx.node_link_graph(raw, directed=True, multigraph=False, edges="links")
            elif "edges" in raw:
                self.graph = nx.node_link_graph(raw, directed=True, multigraph=False, edges="edges")
            else:
                self.graph = nx.DiGraph()
        except Exception:
            self.graph = nx.DiGraph()

    def save(self) -> None:
        data = nx.node_link_data(self.graph, edges="links")
        self.kg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _upsert_node(self, node_id: str, kind: str, label: str, **meta: Any) -> None:
        existing_meta = dict(self.graph.nodes[node_id].get("meta", {})) if node_id in self.graph else {}
        existing_meta.update(meta)
        self.graph.add_node(node_id, id=node_id, kind=kind, label=label, meta=existing_meta)

    def _upsert_edge(self, src: str, dst: str, relation: str, **meta: Any) -> None:
        if src not in self.graph or dst not in self.graph:
            return
        self.graph.add_edge(src, dst, relation=relation, meta=meta)

    def ensure_seeded(self) -> None:
        was_empty = self.graph.number_of_nodes() == 0

        # 1. Root assembly & aerospace materials
        self._upsert_node("Assembly:wing_iyi", "Assembly", "动力翼段 wing_iyi", file="wing_iyi.CATProduct")
        materials = [
            ("7075-T6", "7075-T6 超硬铝合金", 2810.0, 503.0, 71.7),
            ("2024-T3", "2024-T3 硬铝合金", 2780.0, 345.0, 73.1),
            ("6061-T6", "6061-T6 铝合金", 2700.0, 276.0, 68.9),
        ]
        for mcode, mlabel, dens, ys, e_mod in materials:
            self._upsert_node(
                f"Material:{mcode}",
                "Material",
                mlabel,
                density_kg_m3=dens,
                yield_strength_mpa=ys,
                elastic_modulus_gpa=e_mod,
            )

        # 2. Load catalog & param maps
        catalog_parts: dict[str, Any] = {}
        if self.catalog_path.exists():
            try:
                catalog_parts = json.loads(self.catalog_path.read_text(encoding="utf-8")).get("parts", {})
            except Exception:
                catalog_parts = {}

        pmaps: dict[str, dict[str, Any]] = {}
        if self.param_map_dir.exists():
            for yml in sorted(self.param_map_dir.glob("*.yaml")):
                try:
                    d = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
                    pn = str(d.get("part_name") or yml.stem)
                    pmaps[pn] = d
                except Exception:
                    continue

        all_part_names = sorted(set(catalog_parts.keys()) | set(pmaps.keys()))
        for pname in all_part_names:
            cinfo = catalog_parts.get(pname, {})
            pinfo = pmaps.get(pname, {})
            disp = str(pinfo.get("display_name") or cinfo.get("display_name") or pname)
            cat = str(pinfo.get("category") or cinfo.get("category") or cinfo.get("source_group") or "零件")
            params = pinfo.get("parameters", [])
            self._sync_part_internal(
                part_name=pname,
                display_name=disp,
                category=cat,
                parameters=params,
                measure=cinfo.get("measure", {}),
                in_assembly=(cinfo.get("source_group", "example") == "example"),
            )

        # 3. Rules -> Constraint nodes + CONSTRAINS edges
        if self.rules_path.exists():
            try:
                rdata = yaml.safe_load(self.rules_path.read_text(encoding="utf-8")) or {}
                for rule in rdata.get("rules", []):
                    rid = str(rule.get("id", ""))
                    if not rid:
                        continue
                    target = str(rule.get("target", ""))
                    c_id = f"Constraint:{rid}"
                    lo = rule.get("min", {}).get("v") if isinstance(rule.get("min"), dict) else rule.get("min")
                    hi = rule.get("max", {}).get("v") if isinstance(rule.get("max"), dict) else rule.get("max")
                    unit = rule.get("min", {}).get("unit", "") if isinstance(rule.get("min"), dict) else ""
                    self._upsert_node(
                        c_id,
                        "Constraint",
                        f"{rid} ({target})",
                        rule_id=rid,
                        target=target,
                        min=lo,
                        max=hi,
                        unit=unit,
                        source=rule.get("source", ""),
                        message=rule.get("message", ""),
                    )
                    # Connect to matching Parameter nodes
                    for nid, ndata in list(self.graph.nodes(data=True)):
                        if ndata.get("kind") != "Parameter":
                            continue
                        pmeta = ndata.get("meta", {})
                        full_target = f"{pmeta.get('part_name', '')}.{pmeta.get('semantic_name', '')}"
                        if target and fnmatch.fnmatch(full_target, target):
                            self._upsert_edge(c_id, nid, "CONSTRAINS")
            except Exception:
                pass

        # 4. Structural adjacency edges
        for a, b in _ADJACENCY_PAIRS:
            na, nb = f"Part:{a}", f"Part:{b}"
            if na in self.graph and nb in self.graph:
                self._upsert_edge(na, nb, "ADJACENT_TO")

        # 5. Seed representative historical cases only when graph has no DesignCase nodes yet
        has_cases = any(d.get("kind") == "DesignCase" for _, d in self.graph.nodes(data=True))
        if was_empty or not has_cases:
            self._seed_initial_cases()

        self.save()

    def _sync_part_internal(
        self,
        part_name: str,
        display_name: str = "",
        category: str = "",
        parameters: list[dict[str, Any]] | None = None,
        measure: dict[str, Any] | None = None,
        in_assembly: bool = True,
    ) -> None:
        pid = f"Part:{part_name}"
        label = f"{display_name} ({part_name})" if display_name and display_name != part_name else part_name
        self._upsert_node(
            pid,
            "Part",
            label,
            part_name=part_name,
            display_name=display_name or part_name,
            category=category,
            measure=measure or {},
        )
        if in_assembly and "Assembly:wing_iyi" in self.graph:
            self._upsert_edge("Assembly:wing_iyi", pid, "CONTAINS")

        if any(k in part_name.lower() for k in ("skin", "le", "te", "loft")):
            self._upsert_edge(pid, "Material:2024-T3", "MADE_OF")
        else:
            self._upsert_edge(pid, "Material:7075-T6", "MADE_OF")

        for p in parameters or []:
            if not p.get("editable"):
                continue
            sname = str(p.get("semantic_name") or p.get("name") or "")
            if not sname:
                continue
            param_id = f"Parameter:{part_name}.{sname}"
            pdisp = str(p.get("display_name") or sname)
            self._upsert_node(
                param_id,
                "Parameter",
                f"{pdisp} ({sname})",
                part_name=part_name,
                semantic_name=sname,
                display_name=pdisp,
                unit=p.get("unit", "mm"),
                min_val=p.get("min_val"),
                max_val=p.get("max_val"),
                default_value=p.get("default_value", p.get("value")),
            )
            self._upsert_edge(pid, param_id, "HAS_PARAM")

    def sync_part(
        self,
        part_name: str,
        display_name: str = "",
        category: str = "",
        parameters: list[dict[str, Any]] | None = None,
        measure: dict[str, Any] | None = None,
    ) -> None:
        self._sync_part_internal(
            part_name=part_name,
            display_name=display_name,
            category=category,
            parameters=parameters,
            measure=measure,
            in_assembly=False,
        )
        # Attach any matching global wildcard rules
        for cid, cdata in list(self.graph.nodes(data=True)):
            if cdata.get("kind") != "Constraint":
                continue
            target = str((cdata.get("meta") or {}).get("target", ""))
            for nid, ndata in list(self.graph.nodes(data=True)):
                if ndata.get("kind") == "Parameter" and (ndata.get("meta") or {}).get("part_name") == part_name:
                    full_target = f"{part_name}.{(ndata.get('meta') or {}).get('semantic_name', '')}"
                    if target and fnmatch.fnmatch(full_target, target):
                        self._upsert_edge(cid, nid, "CONSTRAINS")
        self.save()

    def _seed_initial_cases(self) -> None:
        seed_cases = [
            {
                "run_id": "seed_case_001",
                "part": "gear_rib",
                "intent": "modify",
                "status": "success",
                "query": "把起落架翼肋的壁厚改成 8 mm",
                "summary": "Web_Thickness=8.0mm 通过全部工艺规则，CATIA 重建成功并减重约 12g",
                "created_at": "2026-12-08T10:15:00",
                "params": {"Web_Thickness": 8.0},
            },
            {
                "run_id": "seed_case_002",
                "part": "aileron_rib",
                "intent": "modify",
                "status": "success",
                "query": "把副翼翼肋切槽阵列数调整为 7 个",
                "summary": "Slot_Pattern_Count=7 在安全区间 [5, 10] 内，CATIA 阵列重建成功",
                "created_at": "2026-12-08T11:20:00",
                "params": {"Slot_Pattern_Count": 7},
            },
            {
                "run_id": "seed_case_003",
                "part": "gear_rib",
                "intent": "modify",
                "status": "rejected",
                "query": "把起落架翼肋的壁厚改成 0.5 mm",
                "summary": "触发工艺规则 [RIB-T-01] 拦截：壁厚 0.5mm 低于最小下限 2.0mm",
                "created_at": "2026-12-08T14:05:00",
                "root_cause": "壁厚低于机加与屈曲下限(2.0mm)",
                "suggestion": "翼肋腹板壁厚不得低于 2.0 mm，建议取 2.0 mm 或在合规区间内优化孔布局。",
            },
            {
                "run_id": "seed_case_004",
                "part": "wing_loft_taper",
                "intent": "create_surface",
                "status": "failed",
                "query": "用 NACA 2412 翼型生成机翼蒙皮并加厚 8 mm",
                "summary": "GSD ThickSurface 失败：加厚厚度 8mm 大于翼型前缘局部最小曲率半径",
                "created_at": "2026-12-08T15:30:00",
                "root_cause": "加厚厚度大于前缘局部曲率半径",
                "suggestion": "NACA 翼型蒙皮加厚建议控制在 1.0~2.0 mm，或改用 CloseSurface 封闭成实体。",
            },
        ]
        for sc in seed_cases:
            cid = f"DesignCase:{sc['run_id']}"
            self._upsert_node(
                cid,
                "DesignCase",
                f"{'✅' if sc['status'] == 'success' else '❌'} {sc['part']} · {sc['run_id'][-8:]}",
                run_id=sc["run_id"],
                part_name=sc["part"],
                intent=sc["intent"],
                status=sc["status"],
                user_query=sc["query"],
                summary=sc["summary"],
                created_at=sc["created_at"],
                params=sc.get("params", {}),
            )
            pid = f"Part:{sc['part']}"
            if pid in self.graph:
                rel = "CREATES" if str(sc["intent"]).startswith("create") else "MODIFIES"
                self._upsert_edge(cid, pid, rel)

            if sc["status"] in ("rejected", "failed"):
                fid = f"FailureCase:{sc['run_id']}"
                rc_key = sc["root_cause"]
                rc_id = f"RootCause:{rc_key}"
                self._upsert_node(
                    fid,
                    "FailureCase",
                    f"失败/拦截: {sc['part']}",
                    run_id=sc["run_id"],
                    part_name=sc["part"],
                    reason=sc["summary"],
                    suggestion=sc["suggestion"],
                )
                self._upsert_node(
                    rc_id,
                    "RootCause",
                    rc_key,
                    cause=rc_key,
                    suggestion=sc["suggestion"],
                )
                self._upsert_edge(cid, fid, "FAILED_WITH")
                self._upsert_edge(fid, rc_id, "CAUSED_BY")

    def _classify_root_cause(self, reason: str, intent: str) -> tuple[str, str]:
        low = reason.lower()
        if "壁厚" in reason or "rib-t-01" in low or "0.5" in reason:
            return (
                "壁厚低于机加与屈曲下限(2.0mm)",
                "翼肋腹板壁厚不得低于 2.0 mm，建议取 ≥ 2.0 mm。",
            )
        if "白名单" in reason or "sys-wl-01" in low:
            return (
                "尝试修改非白名单衍生特征参数",
                "仅修改模型中心已开放白名单的参数，防止 Loft 衍生特征拓扑失效。",
            )
        if "阵列" in reason or "偏移" in reason or "rib-pat" in low or "rib-off" in low:
            return (
                "参数超出特征拓扑安全边界",
                "调整至规则建议区间（如副翼翼肋阵列 [5, 10]，截切偏移 [6, 20] mm）。",
            )
        if "加厚" in reason or "thick" in low or "曲率" in reason:
            return (
                "加厚厚度大于前缘局部曲率半径",
                "减小加厚厚度至 1.0~2.0 mm 或改用 CloseSurface 封闭实体。",
            )
        if "loft" in low or "放样" in reason:
            return (
                "多截面放样参数化方向或间距不兼容",
                "确保至少 2 个截面、展向间距 ≥ 5mm 且点数与闭合方向一致。",
            )
        if "重建" in reason or "update" in low or "catia" in low:
            return (
                "CATIA 几何重建(Update)失败",
                "检查特征父子关系并触发版本回滚，缩小单步调参幅度。",
            )
        if intent.startswith("create"):
            return (
                "参数化生成前置校验未通过",
                "核查输入几何尺寸与孔边距余量（≥ 2.0 mm）后重试。",
            )
        return (
            "工程规则或执行校验未通过",
            "参考工艺审查建议值修正参数后再执行。",
        )

    def record_run_case(self, state: dict[str, Any]) -> dict[str, Any] | None:
        intent = str(state.get("intent", ""))
        reviews = state.get("reviews", {})
        proc_rev = reviews.get("process", {})
        exec_res = state.get("exec_result", {})
        human_dec = state.get("human_decision", {})

        # Skip pure chat or plain info query that had no rule failure or execution
        if intent in ("chat", "query", "") and proc_rev.get("passed", True) and not exec_res:
            return None

        run_id = str(state.get("run_id") or datetime.now().strftime("%Y%m%d_%H%M%S"))
        part_name = (
            str((state.get("plan") or {}).get("part") or "")
            or str((state.get("target") or {}).get("part") or "")
            or str(exec_res.get("part_name") or "")
            or "wing_iyi"
        )
        user_query = str(state.get("user_query", ""))

        status = "success"
        reason = ""
        suggestion = ""
        if proc_rev and not proc_rev.get("passed", True):
            status = "rejected"
            issues = proc_rev.get("issues", [])
            reason = "；".join(str(i.get("message", "")) for i in issues)
            suggs = [f"{i.get('parameter')}={i.get('suggestion')}" for i in issues if i.get("suggestion") is not None]
            suggestion = f"建议调整为 {', '.join(suggs)}" if suggs else ""
        elif human_dec and human_dec.get("approved") is False:
            status = "cancelled"
            reason = str(human_dec.get("feedback") or "人工取消执行")
        elif exec_res and not exec_res.get("ok", True):
            status = "failed"
            reason = str(exec_res.get("error") or state.get("answer") or "CATIA 执行失败")
        elif not exec_res and state.get("errors"):
            status = "failed"
            reason = "；".join(str(e) for e in state.get("errors", []))

        if status == "success":
            if exec_res.get("version_id"):
                summary = (
                    f"版本 {exec_res.get('version_id')} 重建成功，"
                    f"Δ质量 {exec_res.get('mass_delta_g', 0)} g"
                )
            else:
                summary = str(state.get("answer", "")).splitlines()[0][:120] or "执行成功"
        else:
            summary = reason[:160] or f"状态: {status}"

        # Ensure part node exists if it was newly created
        if f"Part:{part_name}" not in self.graph:
            self._sync_part_internal(part_name=part_name, in_assembly=False)

        cid = f"DesignCase:{run_id}"
        icon = "✅" if status == "success" else ("❌" if status == "rejected" else ("⚠️" if status == "failed" else "⏸️"))
        created_at = datetime.now().isoformat(timespec="seconds")
        self._upsert_node(
            cid,
            "DesignCase",
            f"{icon} {part_name} · {run_id[-6:]}",
            run_id=run_id,
            part_name=part_name,
            intent=intent,
            status=status,
            user_query=user_query,
            summary=summary,
            created_at=created_at,
        )
        rel = "CREATES" if intent.startswith("create") else "MODIFIES"
        self._upsert_edge(cid, f"Part:{part_name}", rel)

        root_cause_label = ""
        if status in ("rejected", "failed"):
            rc_key, default_sugg = self._classify_root_cause(reason, intent)
            root_cause_label = rc_key
            final_sugg = suggestion or default_sugg
            fid = f"FailureCase:{run_id}"
            rc_id = f"RootCause:{rc_key}"
            self._upsert_node(
                fid,
                "FailureCase",
                f"避坑案例: {part_name}",
                run_id=run_id,
                part_name=part_name,
                reason=summary,
                suggestion=final_sugg,
            )
            self._upsert_node(
                rc_id,
                "RootCause",
                rc_key,
                cause=rc_key,
                suggestion=final_sugg,
            )
            self._upsert_edge(cid, fid, "FAILED_WITH")
            self._upsert_edge(fid, rc_id, "CAUSED_BY")

        self.save()
        return {
            "id": cid,
            "run_id": run_id,
            "part_name": part_name,
            "intent": intent,
            "status": status,
            "user_query": user_query,
            "summary": summary,
            "root_cause": root_cause_label,
            "created_at": created_at,
        }

    def query_context(self, part_name: str, query: str, intent: str = "") -> dict[str, Any]:
        hit_nodes: list[str] = []
        constraints: list[dict[str, Any]] = []
        adjacent_parts: list[dict[str, Any]] = []
        success_cases: list[dict[str, Any]] = []
        failure_warnings: list[dict[str, Any]] = []

        q_low = (query or "").lower()
        target_parts: list[str] = []
        if part_name and f"Part:{part_name}" in self.graph:
            target_parts.append(part_name)
        else:
            # Scan query for mentioned part names or display names
            for nid, ndata in self.graph.nodes(data=True):
                if ndata.get("kind") != "Part":
                    continue
                meta = ndata.get("meta", {})
                pn = str(meta.get("part_name", ""))
                disp = str(meta.get("display_name", ""))
                if (pn and pn.lower() in q_low) or (disp and disp.lower() in q_low):
                    target_parts.append(pn)

        for pn in target_parts[:3]:
            pid = f"Part:{pn}"
            if pid not in hit_nodes:
                hit_nodes.append(pid)

            # Outgoing edges: HAS_PARAM, MADE_OF, ADJACENT_TO
            for _, dst, edata in self.graph.out_edges(pid, data=True):
                rel = edata.get("relation")
                if rel == "HAS_PARAM":
                    hit_nodes.append(dst)
                    for src, _, c_edata in self.graph.in_edges(dst, data=True):
                        if c_edata.get("relation") == "CONSTRAINS":
                            hit_nodes.append(src)
                            cmeta = self.graph.nodes[src].get("meta", {})
                            constraints.append(
                                {
                                    "rule_id": cmeta.get("rule_id"),
                                    "target": cmeta.get("target"),
                                    "min": cmeta.get("min"),
                                    "max": cmeta.get("max"),
                                    "unit": cmeta.get("unit", ""),
                                    "source": cmeta.get("source", ""),
                                    "message": cmeta.get("message", ""),
                                }
                            )
                elif rel == "MADE_OF":
                    hit_nodes.append(dst)
                elif rel == "ADJACENT_TO":
                    hit_nodes.append(dst)
                    dmeta = self.graph.nodes[dst].get("meta", {})
                    adjacent_parts.append(
                        {
                            "id": dst,
                            "part_name": dmeta.get("part_name", dst),
                            "display_name": dmeta.get("display_name", dst),
                        }
                    )

            # Incoming ADJACENT_TO edges
            for src, _, edata in self.graph.in_edges(pid, data=True):
                if edata.get("relation") == "ADJACENT_TO":
                    hit_nodes.append(src)
                    smeta = self.graph.nodes[src].get("meta", {})
                    adjacent_parts.append(
                        {
                            "id": src,
                            "part_name": smeta.get("part_name", src),
                            "display_name": smeta.get("display_name", src),
                        }
                    )

        # Deduplicate adjacent parts & constraints
        seen_adj: set[str] = set()
        unique_adj: list[dict[str, Any]] = []
        for a in adjacent_parts:
            if a["part_name"] not in seen_adj:
                seen_adj.add(a["part_name"])
                unique_adj.append(a)

        seen_rules: set[str] = set()
        unique_constraints: list[dict[str, Any]] = []
        for c in constraints:
            rid = str(c.get("rule_id", ""))
            if rid and rid not in seen_rules:
                seen_rules.add(rid)
                unique_constraints.append(c)

        # Match historical cases (by part_name or query/root-cause relevance)
        case_candidates: list[tuple[int, dict[str, Any], list[str]]] = []
        q_tokens = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,3}", q_low))
        for nid, ndata in self.graph.nodes(data=True):
            if ndata.get("kind") != "DesignCase":
                continue
            cmeta = ndata.get("meta", {})
            cp = str(cmeta.get("part_name", ""))
            cq = str(cmeta.get("user_query", ""))
            csum = str(cmeta.get("summary", ""))
            score = 0
            if cp and cp in target_parts:
                score += 5
            if intent and cmeta.get("intent") == intent:
                score += 2
            text_blob = f"{cp} {cq} {csum}".lower()
            for tok in q_tokens:
                if tok in text_blob:
                    score += 1
            if score <= 0:
                continue

            linked_nodes = [nid]
            rc_text = ""
            sugg_text = ""
            for _, dst, edata in self.graph.out_edges(nid, data=True):
                if edata.get("relation") == "FAILED_WITH":
                    linked_nodes.append(dst)
                    fmeta = self.graph.nodes[dst].get("meta", {})
                    sugg_text = str(fmeta.get("suggestion", ""))
                    for _, rc_dst, rc_ed in self.graph.out_edges(dst, data=True):
                        if rc_ed.get("relation") == "CAUSED_BY":
                            linked_nodes.append(rc_dst)
                            rc_meta = self.graph.nodes[rc_dst].get("meta", {})
                            rc_text = str(rc_meta.get("cause", ""))
                            if not sugg_text:
                                sugg_text = str(rc_meta.get("suggestion", ""))

            case_info = {
                "id": nid,
                "run_id": cmeta.get("run_id", ""),
                "part_name": cp,
                "status": cmeta.get("status", ""),
                "user_query": cq,
                "summary": csum,
                "root_cause": rc_text,
                "suggestion": sugg_text,
                "created_at": cmeta.get("created_at", ""),
            }
            case_candidates.append((score, case_info, linked_nodes))

        case_candidates.sort(key=lambda x: (x[0], x[1].get("created_at", "")), reverse=True)
        for _, cinfo, lnodes in case_candidates:
            if cinfo["status"] == "success" and len(success_cases) < 3:
                success_cases.append(cinfo)
                hit_nodes.extend(lnodes)
            elif cinfo["status"] in ("rejected", "failed") and len(failure_warnings) < 3:
                failure_warnings.append(cinfo)
                hit_nodes.extend(lnodes)

        # Deduplicate hit_nodes preserving order
        dedup_hits = list(dict.fromkeys(hit_nodes))
        return {
            "part_name": part_name,
            "constraints": unique_constraints,
            "adjacent_parts": unique_adj,
            "similar_success_cases": success_cases,
            "failure_warnings": failure_warnings,
            "hit_node_ids": dedup_hits,
        }

    def list_cases(self, status_filter: str = "all") -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for nid, ndata in self.graph.nodes(data=True):
            if ndata.get("kind") != "DesignCase":
                continue
            m = ndata.get("meta", {})
            st = str(m.get("status", "success"))
            if status_filter == "success" and st != "success":
                continue
            if status_filter == "failure" and st not in ("rejected", "failed"):
                continue
            rc_txt = ""
            sugg_txt = ""
            linked = [nid]
            part_id = f"Part:{m.get('part_name', '')}"
            if part_id in self.graph:
                linked.append(part_id)
            for _, dst, ed in self.graph.out_edges(nid, data=True):
                if ed.get("relation") == "FAILED_WITH":
                    linked.append(dst)
                    fm = self.graph.nodes[dst].get("meta", {})
                    sugg_txt = str(fm.get("suggestion", ""))
                    for _, rc_dst, rc_ed in self.graph.out_edges(dst, data=True):
                        if rc_ed.get("relation") == "CAUSED_BY":
                            linked.append(rc_dst)
                            rc_txt = str(self.graph.nodes[rc_dst].get("meta", {}).get("cause", ""))
            rows.append(
                {
                    "id": nid,
                    "run_id": m.get("run_id", ""),
                    "part_name": m.get("part_name", ""),
                    "intent": m.get("intent", ""),
                    "status": st,
                    "user_query": m.get("user_query", ""),
                    "summary": m.get("summary", ""),
                    "root_cause": rc_txt,
                    "suggestion": sugg_txt,
                    "created_at": m.get("created_at", ""),
                    "linked_nodes": linked,
                }
            )
        rows.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
        return rows

    def export_for_view(
        self,
        filter_mode: str = "all",
        hit_nodes: list[str] | None = None,
    ) -> dict[str, Any]:
        hit_set = set(hit_nodes or [])

        if filter_mode == "hits" and hit_set:
            keep = set(hit_set)
            for nid in list(hit_set):
                if nid in self.graph:
                    keep.update(self.graph.successors(nid))
                    keep.update(self.graph.predecessors(nid))
        elif filter_mode == "structure":
            allowed = {"Assembly", "Part", "Material"}
            keep = {n for n, d in self.graph.nodes(data=True) if d.get("kind") in allowed}
        elif filter_mode == "rules":
            allowed = {"Part", "Parameter", "Constraint"}
            keep = {n for n, d in self.graph.nodes(data=True) if d.get("kind") in allowed}
        elif filter_mode == "cases":
            allowed = {"Part", "DesignCase", "FailureCase", "RootCause"}
            keep = {n for n, d in self.graph.nodes(data=True) if d.get("kind") in allowed}
        else:
            keep = set(self.graph.nodes())

        sub = self.graph.subgraph(keep)
        nodes_out = []
        for nid, ndata in sub.nodes(data=True):
            nodes_out.append(
                {
                    "id": nid,
                    "kind": ndata.get("kind", "Part"),
                    "label": ndata.get("label", nid),
                    "meta": ndata.get("meta", {}),
                    "hit": nid in hit_set,
                }
            )
        edges_out = []
        for src, dst, edata in sub.edges(data=True):
            edges_out.append(
                {
                    "source": src,
                    "target": dst,
                    "relation": edata.get("relation", ""),
                    "hit": (src in hit_set and dst in hit_set),
                }
            )

        return {
            "nodes": nodes_out,
            "edges": edges_out,
            "stats": self.stats(),
        }

    def stats(self) -> dict[str, Any]:
        kinds: dict[str, int] = {}
        success_cases = 0
        failure_cases = 0
        for _, ndata in self.graph.nodes(data=True):
            k = str(ndata.get("kind", "Other"))
            kinds[k] = kinds.get(k, 0) + 1
            if k == "DesignCase":
                st = (ndata.get("meta") or {}).get("status", "")
                if st == "success":
                    success_cases += 1
                elif st in ("rejected", "failed"):
                    failure_cases += 1
        return {
            "total_nodes": self.graph.number_of_nodes(),
            "total_edges": self.graph.number_of_edges(),
            "parts": kinds.get("Part", 0),
            "parameters": kinds.get("Parameter", 0),
            "constraints": kinds.get("Constraint", 0),
            "design_cases": kinds.get("DesignCase", 0),
            "success_cases": success_cases,
            "failure_cases": failure_cases,
            "kg_path": str(self.kg_path),
        }
