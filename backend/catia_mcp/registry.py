"""Register WingMind functions as one native CATIAMCPServer tool module."""

from __future__ import annotations

import inspect
from typing import Any, Callable

from pydantic import BaseModel, TypeAdapter

ToolFn = Callable[..., dict[str, Any]]


class WingMindTools:
    # Some functions inspect local files only. get_status must never launch CATIA.
    manages_connection = True
    read_only = frozenset({
        "get_status", "list_parts", "list_versions", "list_features", "list_parameters",
        "get_parameter", "get_assembly_tree", "measure_part", "open_part", "connect_catia",
    })

    def __init__(self) -> None:
        self._functions: dict[str, ToolFn] = {}
        self._definitions: list[dict[str, Any]] = []

    def tool(self, *, spec: type[BaseModel] | None = None) -> Callable[[ToolFn], ToolFn]:
        def register(func: ToolFn) -> ToolFn:
            name = func.__name__
            if name in self._functions:
                raise ValueError(f"Duplicate WingMind tool: {name}")
            schema = TypeAdapter(func).json_schema()
            if spec is not None:
                # JSON Schema references resolve from the tool's input root.
                fields = spec.model_json_schema()
                schema["$defs"] = fields.pop("$defs", {})
                schema["properties"]["spec"] = fields
            self._functions[name] = func
            self._definitions.append({
                "name": name,
                "description": inspect.getdoc(func) or name,
                "inputSchema": schema,
            })
            return func
        return register

    def get_tool_definitions(self) -> list[dict[str, Any]]:
        return self._definitions

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = self._functions[name](**arguments)
        result.setdefault("ok", True)
        return result
