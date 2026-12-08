"""Read-only GitHub issue fetcher: CLI (`issues`), Python API and agent tool."""

from heyagent.issues.fetcher import (
    IssueFetchError,
    build_query,
    diff_new,
    fetch_github_issues,
    load_config,
    speak_summary,
    to_markdown,
)
from heyagent.issues.tool import TOOL_DEFINITION, openai_tool_definition, run_tool

__all__ = [
    "IssueFetchError",
    "TOOL_DEFINITION",
    "build_query",
    "diff_new",
    "fetch_github_issues",
    "load_config",
    "openai_tool_definition",
    "run_tool",
    "speak_summary",
    "to_markdown",
]
