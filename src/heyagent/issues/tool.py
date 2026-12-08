"""The github_issues tool definition, for agents that support tool calls."""

from __future__ import annotations

from typing import Any

from heyagent.issues.fetcher import IssueFetchError, fetch_github_issues, speak_summary

NAME = "github_issues"

DESCRIPTION = (
    "Find fresh, open GitHub issues that are free to pick up, newest first. Read-only: it only searches. "
    "With no arguments it uses the user's configured orgs, repos and labels. "
    "Returns a list of issues (repo, number, title, labels, age, comment_count, url) and a one-sentence "
    "spoken summary you can read out as-is."
)

PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "orgs": {
            "type": "array",
            "items": {"type": "string"},
            "description": "GitHub orgs to search, e.g. [\"mesa\"]. Leave out to use the configured scope.",
        },
        "repos": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Repos as owner/name, e.g. [\"mesa/mesa-llm\"]. Leave out to use the configured scope.",
        },
        "labels": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Match issues with any of these labels. Default: [\"good first issue\"].",
        },
        "unassigned": {"type": "boolean", "description": "Only issues nobody is assigned to. Default true."},
        "exclude_linked_pr": {
            "type": "boolean",
            "description": "Skip issues that already have a linked pull request. Default true.",
        },
        "since_days": {
            "type": "integer",
            "minimum": 1,
            "maximum": 365,
            "description": "Only issues created in the last N days. Default 7.",
        },
        "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "How many issues to return. Default 5."},
    },
    "additionalProperties": False,
}

# Anthropic Messages API shape.
TOOL_DEFINITION: dict[str, Any] = {"name": NAME, "description": DESCRIPTION, "input_schema": PARAMETERS}


def openai_tool_definition() -> dict[str, Any]:
    """The same tool in the OpenAI / JSON-schema function-calling shape."""
    return {"type": "function", "function": {"name": NAME, "description": DESCRIPTION, "parameters": PARAMETERS}}


def run_tool(arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run the tool with arguments from a model. Never raises; errors come back as {"error": ...}."""
    args = {k: v for k, v in (arguments or {}).items() if k in PARAMETERS["properties"]}
    try:
        issues = fetch_github_issues(**args)
    except IssueFetchError as e:
        return {"error": str(e)}
    except (TypeError, ValueError) as e:
        return {"error": f"Bad arguments: {e}"}
    return {"issues": issues, "summary": speak_summary(issues)}
