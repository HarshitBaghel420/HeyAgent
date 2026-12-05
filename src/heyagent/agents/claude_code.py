"""Claude Code (`claude`) in print mode, streaming JSON, resumed by session id."""

from __future__ import annotations

from typing import Any

from heyagent.agents.base import CliAgent


class ClaudeCodeAgent(CliAgent):
    type_name = "claude-code"
    default_command = "claude"

    def build_args(self, session_id: str | None) -> list[str]:
        args = [
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--append-system-prompt",
            " ".join(self.prompt.split()),
        ]
        if session_id:
            args += ["--resume", session_id]
        return args

    def parse_line(self, obj: dict[str, Any], state: dict[str, Any]) -> str | None:
        kind = obj.get("type")
        if obj.get("session_id"):
            state["session_id"] = obj["session_id"]
        if kind == "assistant":
            content = (obj.get("message") or {}).get("content") or []
            texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
            text = " ".join(t for t in texts if t).strip()
            return text or None
        if kind == "result":
            if obj.get("is_error"):
                state["error"] = obj.get("result") or obj.get("subtype") or "error"
            # The final result repeats the last assistant text; keep it only if nothing streamed.
            if not state["spoken"] and isinstance(obj.get("result"), str):
                state["final"] = obj["result"]
        return None
