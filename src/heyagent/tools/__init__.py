"""Tools that HeyAgent can hand to agents which support tool calls (e.g. the `anthropic` agent type).

Each tool is a definition (name, description, JSON schema) plus a handler that
takes the model's arguments and returns something JSON-serialisable.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from heyagent.issues import tool as _github_issues

Handler = Callable[[dict[str, Any]], Any]

REGISTRY: dict[str, tuple[dict[str, Any], Handler]] = {
    _github_issues.NAME: (_github_issues.TOOL_DEFINITION, _github_issues.run_tool),
}

DEFAULT_TOOLS = [_github_issues.NAME]


def definitions(names: list[str] | None = None) -> list[dict[str, Any]]:
    names = DEFAULT_TOOLS if names is None else names
    return [REGISTRY[n][0] for n in names if n in REGISTRY]


def call(name: str, arguments: dict[str, Any] | None) -> str:
    """Run a registered tool and return its result as a JSON string for the model."""
    if name not in REGISTRY:
        return json.dumps({"error": f"Unknown tool: {name}"})
    try:
        result = REGISTRY[name][1](arguments or {})
    except Exception as e:  # a tool must never crash the voice loop
        result = {"error": f"{name} failed: {e}"}
    return json.dumps(result)
