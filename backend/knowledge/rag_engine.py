from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import chromadb
import numpy as np
import yaml

from backend.config import load_settings, resolve_path

# Bilingual aviation CAD synonym clusters for semantic recall without internet model download
_SYNONYM_GROUPS: list[set[str]] = [
    {"壁厚", "板厚", "腹板", "厚度", "web_thickness", "thickness", "thin"},
    {"翼肋", "肋", "rib", "aileron_rib", "gear_rib", "bomb_rib", "hydra_rib"},
    {"副翼", "aileron", "aileron_rib", "aileron_skin", "beams_aileron"},
    {"起落架", "齿轮舱", "gear", "gear_rib", "oleo", "wheel", "gear_door"},
    {"蒙皮", "skin", "aileron_skin", "tank_skin", "skin_thickness"},
    {"减轻孔", "切槽", "孔径", "孔数", "阵列", "slot", "pattern", "hole", "pocket"},
    {"边距", "孔距", "间距", "edge_distance", "spacing"},
    {"圆角", "倒圆", "铣削", "刀具", "fillet", "fillet_radius"},
    {"倒角", "chamfer"},
    {"销钉", "铰链", "pin", "pin_radius", "hinge"},
    {"翼梁", "主梁", "beam", "rib_beams", "beams_aileron"},
    {"加厚", "自交", "曲率", "thicksurface", "thick_surface", "offset", "gsd", "创成式", "曲面"},
    {"放样", "多截面", "样条", "loft", "spline", "naca", "翼型"},
    {"封闭", "缝合", "容差", "closesurface", "close_surface", "join", "tolerance"},
    {"屈曲", "剪切", "裕度", "强度", "buckling", "shear", "margin"},
    {"材料", "铝合金", "密度", "7075", "2024", "6061", "alloy", "density"},
    {"法兰", "螺栓孔", "分度圆", "flange", "bolt"},
    {"工程图", "图纸", "标题栏", "国标", "a3", "gb", "drawing", "drafting"},
    {"白名单", "参数", "回滚", "重建", "whitelist", "rollback", "update"},
]

_TOKEN_TO_CONCEPT: dict[str, str] = {}
for idx, grp in enumerate(_SYNONYM_GROUPS):
    tag = f"__CONCEPT_{idx}__"
    for tok in grp:
        _TOKEN_TO_CONCEPT[tok.lower()] = tag


_CONSTRAINT_RE = re.compile(r"<!--\s*constraint:\s*(.+?)\s*-->", flags=re.IGNORECASE)


def _parse_constraint_comment(line: str, default_source: str) -> dict[str, Any] | None:
    m = _CONSTRAINT_RE.search(line)
    if not m:
        return None
    raw = m.group(1)
    parsed: dict[str, Any] = {"source": default_source}
    for part in raw.split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip().lower()
        v = v.strip()
        if k in ("min", "max"):
            try:
                parsed[k] = float(v)
            except ValueError:
                pass
        else:
            parsed[k] = v
    if "param" not in parsed:
        return None
    return parsed


class ChineseEngineeringEmbedder:
    """Offline bilingual aerospace-CAD dense vector embedder (512-dim L2-normalized)."""

    DIM = 512

    @classmethod
    def tokenize(cls, text: str) -> list[tuple[str, float]]:
        low = (text or "").lower()
        features: list[tuple[str, float]] = []

        # 1. ASCII/alphanumeric technical identifiers (e.g., 7075-t6, naca2412, rib-t-01, web_thickness)
        ascii_tokens = re.findall(r"[a-z0-9_]+(?:[-.][a-z0-9_]+)*", low)
        for tok in ascii_tokens:
            features.append((f"a:{tok}", 1.8))
            if "_" in tok or "-" in tok:
                for sub in re.split(r"[-_.]", tok):
                    if sub:
                        features.append((f"as:{sub}", 1.1))
            if tok in _TOKEN_TO_CONCEPT:
                features.append((_TOKEN_TO_CONCEPT[tok], 2.2))

        # 2. CJK contiguous segments -> unigrams, bigrams, trigrams + synonym concepts
        cjk_segments = re.findall(r"[\u4e00-\u9fff]+", low)
        for seg in cjk_segments:
            n = len(seg)
            for i in range(n):
                ch = seg[i]
                features.append((f"c1:{ch}", 0.5))
                if i + 1 < n:
                    bg = seg[i : i + 2]
                    features.append((f"c2:{bg}", 1.5))
                if i + 2 < n:
                    tg = seg[i : i + 3]
                    features.append((f"c3:{tg}", 1.8))
                if i + 3 < n:
                    qg = seg[i : i + 4]
                    features.append((f"c4:{qg}", 1.6))

        # 3. Synonym concept expansion for Chinese phrases present in text
        for kw, concept_tag in _TOKEN_TO_CONCEPT.items():
            if len(kw) >= 2 and any("\u4e00" <= ch <= "\u9fff" for ch in kw):
                if kw in low:
                    features.append((concept_tag, 2.4))
                    features.append((f"kw:{kw}", 1.6))

        return features

    @classmethod
    def embed(cls, text: str) -> list[float]:
        vec = np.zeros(cls.DIM, dtype=np.float32)
        for feat, weight in cls.tokenize(text):
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            h_val = int.from_bytes(digest, "little")
            idx = h_val % cls.DIM
            sign = 1.0 if ((h_val >> 16) & 1) == 0 else -1.0
            vec[idx] += sign * weight
        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            vec /= norm
        return vec.tolist()

    @classmethod
    def embed_batch(cls, texts: list[str]) -> list[list[float]]:
        return [cls.embed(t) for t in texts]


class EngineeringRAG:
    """ChromaDB-backed aerospace & CATIA engineering specification RAG engine."""

    COLLECTION_NAME = "wingmind_engineering_kb"

    def __init__(
        self,
        chroma_dir: Path | None = None,
        docs_dir: Path | None = None,
        param_map_dir: Path | None = None,
        rules_path: Path | None = None,
    ) -> None:
        settings = load_settings()
        paths = settings.get("paths", {})
        self.chroma_dir = chroma_dir or resolve_path(paths.get("chroma_dir", "workspace/chroma_db"))
        self.docs_dir = docs_dir or resolve_path(paths.get("knowledge_docs_dir", "backend/knowledge/docs"))
        self.param_map_dir = param_map_dir or resolve_path(paths.get("param_map_dir", "config/param_map"))
        self.rules_path = rules_path or resolve_path(paths.get("rules_path", "config/rules/rules.yaml"))
        self.manifest_path = self.chroma_dir / "index_manifest.json"

        self.chroma_dir.mkdir(parents=True, exist_ok=True)
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(self.chroma_dir))
        self._collection = self._client.get_or_create_collection(
            name=self.COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
            embedding_function=None,
        )
        self.ensure_indexed()

    def _compute_fingerprint(self) -> str:
        items: list[str] = []
        for folder, pat in ((self.docs_dir, "*.md"), (self.param_map_dir, "*.yaml")):
            if folder.exists():
                for f in sorted(folder.glob(pat)):
                    st = f.stat()
                    items.append(f"{f.name}:{st.st_size}:{int(st.st_mtime_ns)}")
        if self.rules_path.exists():
            st = self.rules_path.stat()
            items.append(f"{self.rules_path.name}:{st.st_size}:{int(st.st_mtime_ns)}")
        return hashlib.sha256("|".join(items).encode("utf-8")).hexdigest()

    def _collect_records(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []

        # 1. Markdown documents K1-K7
        if self.docs_dir.exists():
            for md_file in sorted(self.docs_dir.glob("*.md")):
                cat = md_file.stem.split("_", 1)[0].upper()
                text = md_file.read_text(encoding="utf-8")
                sections = re.split(r"(?m)^##\s+", text)
                for idx, sec in enumerate(sections):
                    sec = sec.strip()
                    if not sec or (idx == 0 and sec.startswith("# ")):
                        continue
                    lines = sec.splitlines()
                    title = lines[0].strip().lstrip("#").strip()
                    body_lines: list[str] = []
                    constraints: list[dict[str, Any]] = []
                    short_title = re.sub(r"^[A-Za-z0-9-]+\s+", "", title)
                    source = f"{cat}/{short_title}"
                    for ln in lines[1:]:
                        c = _parse_constraint_comment(ln, source)
                        if c is not None:
                            constraints.append(c)
                        else:
                            body_lines.append(ln)
                    body = "\n".join(body_lines).strip()
                    if not body:
                        continue
                    chunk_id = f"{md_file.stem}::{idx}"
                    records.append(
                        {
                            "id": chunk_id,
                            "category": cat,
                            "title": title,
                            "source": source,
                            "content": body,
                            "constraints": constraints,
                        }
                    )

        # 2. Engineering rules from rules.yaml
        if self.rules_path.exists():
            data = yaml.safe_load(self.rules_path.read_text(encoding="utf-8")) or {}
            for rule in data.get("rules", []):
                rid = str(rule.get("id", "RULE"))
                target = str(rule.get("target", ""))
                rtype = str(rule.get("type", "range"))
                src = str(rule.get("source", f"rule:{rid}"))
                msg = str(rule.get("message", ""))
                constraints: list[dict[str, Any]] = []
                if rtype == "range":
                    lo = rule.get("min", {}).get("v") if isinstance(rule.get("min"), dict) else rule.get("min")
                    hi = rule.get("max", {}).get("v") if isinstance(rule.get("max"), dict) else rule.get("max")
                    unit = rule.get("min", {}).get("unit", "") if isinstance(rule.get("min"), dict) else ""
                    param_name = target.split(".")[-1] if "." in target else target
                    c_item: dict[str, Any] = {"param": param_name, "unit": unit, "source": f"rule:{rid}", "rule": rid}
                    if lo is not None:
                        c_item["min"] = float(lo)
                    if hi is not None:
                        c_item["max"] = float(hi)
                    constraints.append(c_item)
                    bounds_txt = f"允许区间 [{lo}, {hi}] {unit}".strip()
                else:
                    bounds_txt = f"表达式约束 {rule.get('expr', '')}"
                records.append(
                    {
                        "id": f"rule::{rid}",
                        "category": "RULES",
                        "title": f"工程规则 {rid} ({target})",
                        "source": src,
                        "content": f"规则编号 `{rid}` 作用目标 `{target}`：{bounds_txt}。{msg}",
                        "constraints": constraints,
                    }
                )

        # 3. Dynamic K4 part cards from config/param_map/*.yaml
        if self.param_map_dir.exists():
            for yml in sorted(self.param_map_dir.glob("*.yaml")):
                pdata = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
                pname = str(pdata.get("part_name") or yml.stem)
                disp = str(pdata.get("display_name") or pname)
                cat = str(pdata.get("category") or "零件")
                desc = str(pdata.get("description") or "")
                params = pdata.get("parameters", [])
                editable = [p for p in params if p.get("editable")]
                param_lines = []
                constraints = []
                for p in editable:
                    sname = p.get("semantic_name", "")
                    pdisp = p.get("display_name", sname)
                    unit = p.get("unit", "")
                    lo, hi = p.get("min_val"), p.get("max_val")
                    default_v = p.get("default_value")
                    aliases = "、".join(str(a) for a in p.get("aliases", [])[:5])
                    param_lines.append(
                        f"- {pdisp} (`{sname}`): 默认 {default_v} {unit}, 白名单区间 [{lo}, {hi}] {unit}"
                        + (f", 别名: {aliases}" if aliases else "")
                    )
                    if sname and (lo is not None or hi is not None):
                        c_item = {"param": sname, "unit": unit, "source": f"K4/{pname}"}
                        if lo is not None:
                            c_item["min"] = float(lo)
                        if hi is not None:
                            c_item["max"] = float(hi)
                        constraints.append(c_item)
                content_parts = [f"零件 `{pname}`（{disp}，分类：{cat}）：{desc}"]
                if param_lines:
                    content_parts.append("可调白名单参数：\n" + "\n".join(param_lines))
                else:
                    content_parts.append("当前为只读/展示零件（未开放可调参数）。")
                records.append(
                    {
                        "id": f"partcard::{pname}",
                        "category": "K4",
                        "title": f"零件知识卡：{disp} ({pname})",
                        "source": f"K4/零件档案:{pname}",
                        "content": "\n".join(content_parts),
                        "constraints": constraints,
                    }
                )

        return records

    def ensure_indexed(self, force_rebuild: bool = False) -> int:
        fp = self._compute_fingerprint()
        old_fp = ""
        if self.manifest_path.exists():
            try:
                old_fp = json.loads(self.manifest_path.read_text(encoding="utf-8")).get("fingerprint", "")
            except Exception:
                old_fp = ""

        count = self._collection.count()
        if not force_rebuild and count > 0 and fp == old_fp:
            return count

        records = self._collect_records()
        # Recreate collection cleanly so deleted/edited chunks do not linger
        try:
            self._client.delete_collection(self.COLLECTION_NAME)
        except Exception:
            pass
        self._collection = self._client.get_or_create_collection(
            name=self.COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
            embedding_function=None,
        )

        if records:
            ids = [r["id"] for r in records]
            docs = [f"{r['title']}\n{r['content']}" for r in records]
            embs = ChineseEngineeringEmbedder.embed_batch(docs)
            metas = [
                {
                    "category": r["category"],
                    "title": r["title"],
                    "source": r["source"],
                    "constraints_json": json.dumps(r["constraints"], ensure_ascii=False),
                }
                for r in records
            ]
            self._collection.upsert(ids=ids, documents=docs, embeddings=embs, metadatas=metas)

        self.manifest_path.write_text(
            json.dumps({"fingerprint": fp, "count": len(records)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return len(records)

    def search(
        self,
        query: str,
        top_k: int = 5,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return []
        total = self._collection.count()
        if total == 0:
            return []

        n_res = min(max(top_k * 4, 15), total)
        q_emb = ChineseEngineeringEmbedder.embed(q)
        where_arg = {"category": category} if category and category != "ALL" else None
        raw = self._collection.query(
            query_embeddings=[q_emb],
            n_results=n_res,
            where=where_arg,
            include=["documents", "metadatas", "distances"],
        )

        ids_list = (raw.get("ids") or [[]])[0]
        docs_list = (raw.get("documents") or [[]])[0]
        metas_list = (raw.get("metadatas") or [[]])[0]
        dists_list = (raw.get("distances") or [[]])[0]

        q_feats = {f for f, _ in ChineseEngineeringEmbedder.tokenize(q)}
        q_low = q.lower()

        reranked: list[dict[str, Any]] = []
        for cid, doc, meta, dist in zip(ids_list, docs_list, metas_list, dists_list):
            meta = meta or {}
            cos_sim = max(0.0, 1.0 - float(dist))
            title = str(meta.get("title", ""))
            source = str(meta.get("source", ""))
            cat = str(meta.get("category", ""))

            # Hybrid lexical + title overlap reranking boost
            doc_feats = {f for f, _ in ChineseEngineeringEmbedder.tokenize(doc)}
            overlap = len(q_feats & doc_feats) / max(1, len(q_feats))
            title_bonus = 0.0
            for tok in re.findall(r"[a-z0-9_-]{2,}|[\u4e00-\u9fff]{2,4}", q_low):
                if tok in title.lower():
                    title_bonus += 0.12
                elif tok in source.lower():
                    title_bonus += 0.08
            title_bonus = min(title_bonus, 0.35)

            final_score = min(0.999, round(0.62 * cos_sim + 0.28 * overlap + title_bonus, 3))
            body = doc.split("\n", 1)[1].strip() if "\n" in doc else doc

            try:
                constraints = json.loads(meta.get("constraints_json") or "[]")
            except Exception:
                constraints = []

            reranked.append(
                {
                    "id": cid,
                    "category": cat,
                    "title": title,
                    "source": source,
                    "content": body,
                    "score": final_score,
                    "constraints": constraints,
                }
            )

        reranked.sort(key=lambda x: x["score"], reverse=True)
        return reranked[:top_k]

    @staticmethod
    def extract_constraints(hits: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        for h in hits:
            for c in h.get("constraints", []):
                p = c.get("param")
                if not p:
                    continue
                if p not in merged:
                    merged[p] = dict(c)
                else:
                    if "min" in c:
                        merged[p]["min"] = max(float(merged[p].get("min", -1e18)), float(c["min"]))
                    if "max" in c:
                        merged[p]["max"] = min(float(merged[p].get("max", 1e18)), float(c["max"]))
        return merged

    def add_custom_entry(
        self,
        title: str,
        category: str,
        content: str,
        source: str = "",
    ) -> dict[str, Any]:
        cat = (category or "K7").strip().upper()
        title_s = title.strip()
        content_s = content.strip()
        src_s = source.strip() or f"{cat}/{title_s}"
        custom_file = self.docs_dir / "K7_custom_notes.md"
        if not custom_file.exists():
            custom_file.write_text("# K7 自定义工程经验与规范补充\n\n", encoding="utf-8")
        with custom_file.open("a", encoding="utf-8") as f:
            f.write(f"## {cat}-CUSTOM {title_s}\n")
            f.write(f"来源：{src_s}\n\n{content_s}\n\n")
        self.ensure_indexed(force_rebuild=True)
        return {
            "ok": True,
            "title": title_s,
            "category": cat,
            "source": src_s,
            "total": self._collection.count(),
        }

    def stats(self) -> dict[str, Any]:
        total = self._collection.count()
        by_cat: dict[str, int] = {}
        if total > 0:
            res = self._collection.get(include=["metadatas"])
            for m in res.get("metadatas") or []:
                c = str((m or {}).get("category", "OTHER"))
                by_cat[c] = by_cat.get(c, 0) + 1
        return {
            "total_chunks": total,
            "by_category": by_cat,
            "chroma_dir": str(self.chroma_dir),
        }
