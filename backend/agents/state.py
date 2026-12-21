from __future__ import annotations

from typing import Any, TypedDict


class WingState(TypedDict, total=False):
    run_id: str
    user_query: str
    intent: str
    target: dict[str, Any]
    model_snapshot: dict[str, Any]
    rag_knowledge: list[dict[str, Any]]
    kg_cases: dict[str, Any]
    kg_hit_nodes: list[str]
    constraints: dict[str, Any]
    plan: dict[str, Any]
    reviews: dict[str, Any]
    errors: list[str]
    iteration: int
    max_retries: int
    require_human_approval: bool
    human_decision: dict[str, Any]
    awaiting_approval: bool
    exec_result: dict[str, Any]
    evaluation: dict[str, Any]
    version_id: str
    artifacts: dict[str, Any]
    answer: str
    llm_mode: str
    history: list[dict[str, Any]]
