"""Curated feature plans plus filtered observations from the local CATIA project.

Only the example geometry and categorical observations go into the model context.
History text, object names, file paths, unverified plans and CAD files stay local.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import yaml

from backend.config import resolve_path
from backend.engineering.schemas import CUT_OPS, DETAIL_OPS, SKETCH_OPS

CASE_FILE = Path(__file__).with_suffix(".yaml")


def load_cases() -> dict[str, dict[str, Any]]:
    return yaml.safe_load(CASE_FILE.read_text(encoding="utf-8"))


def matches(text: str, keywords: list[str]) -> bool:
    text = text.lower()
    return any(
        bool(re.search(rf"(?<![a-z]){re.escape(word)}s?(?![a-z])", text)) if word.isascii()
        else word in text
        for word in keywords
    )


def _local_record(path: Path) -> dict[str, Any]:
    try:
        record = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def _historical_warning(record: dict[str, Any]) -> str:
    """Do not teach the model to repeat a known false positive or a no-op cut."""
    try:
        issues = record["reviews"]["process"]["issues"]
        steps = record["plan"]["spec"]["steps"]
        if any(i["rule_id"] == "BUILD-SOL-BOLT-03" for i in issues):
            return "历史分度圆校验曾把轮辋当作轴孔，须按被切的辐板截面复核。"
        if not steps or steps[0]["op"] != "pad" or not all(s["op"] == "pocket" for s in steps[1:]):
            return ""
        if len(steps) < 2:
            return ""
        profile = steps[0]["profile"]
        outer = profile.get("outer_diameter") or profile["diameter"]
        inner = profile.get("inner_diameter") or 0
        base = math.pi * (outer**2 - inner**2) * steps[0]["height_or_depth"] / 4000
        measured = record["exec_result"]["measure"]["volume_cm3"]
        if math.isclose(base, measured, abs_tol=0.0001):
            return "历史切孔后体积未变。请检查局部材料、孔起点和切削方向。"
    except (TypeError, KeyError, IndexError, AttributeError, OverflowError):
        return ""
    return ""


def _measured_chain(record: dict[str, Any]) -> str:
    """Accept only executed, volume-checked solid operations; never copy names or numbers."""
    try:
        result = record["exec_result"]
        if not result["ok"] or result.get("builder") != "solid":
            return ""
        features = result["features_created"]
        plan = record["plan"]["spec"]["steps"]
        if not features or len(features) != len(plan):
            return ""
        ops = []
        for feature, step in zip(features, plan):
            op = feature["op"]
            delta = float(feature["volume_delta_cm3"])
            if op not in SKETCH_OPS | DETAIL_OPS or op != step["op"] or not math.isfinite(delta) or delta == 0:
                return ""
            if op in CUT_OPS and delta > 0:
                return ""
            if op in {"pad", "rib", "shaft"} and delta < 0:
                return ""
            ops.append(op)
        return " → ".join(ops[:20])
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return ""


def modeling_cases(
    query: str, paths: dict[str, str], successes: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Return matching examples only. Local catalog and run history are optional."""
    matched = [(key, case) for key, case in load_cases().items() if matches(query, case["keywords"])]
    if not matched:
        return []
    catalog = _local_record(resolve_path(paths["catalog_path"])) if paths.get("catalog_path") else {}
    examples = []
    for key, case in matched[:2]:
        observed = []
        for ref in case.get("catalog", []):
            part = (catalog.get("parts") or {}).get(ref, {})
            for body in part.get("features", {}).get("bodies", []):
                chain = [
                    item["type"] for item in body.get("shapes", [])
                    if item.get("type") in {"Shaft", "Groove", "Pad", "Pocket", "RectPattern", "CircPattern", "Shell", "Hole"}
                ]
                if chain:
                    observed.append(" → ".join(chain[:16]))
        warnings = []
        verified = []
        if paths.get("history_dir"):
            for run_id in case.get("history", []):
                if not re.fullmatch(r"\d{8}_\d{6}_[a-f0-9]{6}", run_id):
                    continue
                info = _local_record(resolve_path(paths["history_dir"]) / f"{run_id}.json")
                warning = _historical_warning(info)
                if warning and warning not in warnings:
                    warnings.append(warning)
            for hit in (successes or [])[:3]:
                run_id = str(hit.get("run_id", ""))
                if not re.fullmatch(r"\d{8}_\d{6}_[a-f0-9]{6}", run_id):
                    continue
                info = _local_record(resolve_path(paths["history_dir"]) / f"{run_id}.json")
                if not matches(str(info.get("user_query", "")), case["keywords"]):
                    continue
                chain = _measured_chain(info)
                if chain and chain not in verified:
                    verified.append(chain)
        examples.append({
            "family": key,
            "label": case["label"],
            "notes": case["notes"],
            "example_steps": case["steps"],
            "observed_feature_types": observed,
            "measured_feature_chains": verified,
            "historical_warnings": warnings,
        })
    return examples
