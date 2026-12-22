"""Claude Code (`claude`) in print mode, streaming JSON, resumed by session id."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from heyagent import computer, paths
from heyagent.agents.activity import describe_tool
from heyagent.agents.base import CliAgent


HOOK_ARGS_SINCE = (2, 1, 139)  # first Claude Code that starts a hook program without a shell


def _version(text: Any) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", str(text or ""))[:3])


class ClaudeCodeAgent(CliAgent):
    type_name = "claude-code"
    default_command = "claude"
    _warned_old = False

    @property
    def computer_use(self) -> bool:
        """Screen reading + app control through Cua Driver. Only with voice approvals, so every click
        and keystroke is asked out loud first."""
        return computer.enabled(self.cfg.get("computer_use")) and self.cfg.get("approvals", "voice") == "voice"

    def build_args(self, session_id: str | None) -> list[str]:
        prompt = self.prompt + (" " + computer.PROMPT if self.computer_use else "")
        args = [
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--append-system-prompt",
            " ".join(prompt.split()),
        ]
        if session_id:
            args += ["--resume", session_id]
        if self.cfg.get("approvals", "voice") == "voice":
            args += ["--settings", str(self.approval_settings_file())]
        if self.computer_use:
            args += ["--mcp-config", str(computer.write_mcp_config(self.cfg.get("computer_use"), paths.data_dir()))]
        return args

    def check(self) -> tuple[bool, str]:
        ok, detail = super().check()
        cu = self.cfg.get("computer_use")
        if ok and computer.enabled(cu):
            if self.cfg.get("approvals", "voice") != "voice":
                detail += "; computer use is OFF because it needs approvals = \"voice\""
            elif computer.driver_path(cu):
                detail += f"; computer use via {computer.driver_path(cu)}"
            else:
                detail += f"; computer use: '{computer.settings(cu)['command']}' not found (install Cua Driver)"
        return ok, detail

    def extra_env(self) -> dict[str, str]:
        return {"HEYAGENT_APPROVAL_TIMEOUT": str(self.cfg.get("approval_timeout", 90))}

    @staticmethod
    def approval_settings_file() -> Path:
        """A settings file that adds HeyAgent's voice-approval hook (merged with your own settings)."""
        from heyagent.approve import HOOK_MATCHER

        # "args" makes Claude Code start Python itself. As one shell command it failed on Windows
        # without Git Bash: hooks run in PowerShell there, where `"python.exe" -m ...` is a syntax error,
        # and every command was then refused without a question.
        settings = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": HOOK_MATCHER,
                        "hooks": [{"type": "command", "command": Path(sys.executable).as_posix(),
                                   "args": ["-m", "heyagent.approve"], "timeout": 300}],
                    }
                ]
            }
        }
        f = paths.data_dir() / "claude-voice-approvals.json"
        text = json.dumps(settings, indent=2)
        if not f.exists() or f.read_text(encoding="utf-8") != text:
            f.write_text(text, encoding="utf-8")
        return f

    def parse_line(self, obj: dict[str, Any], state: dict[str, Any]) -> str | None:
        kind = obj.get("type")
        if obj.get("session_id"):
            state["session_id"] = obj["session_id"]
        if kind == "system" and obj.get("subtype") == "init" and not self._warned_old:
            version = _version(obj.get("claude_code_version"))
            if version and version < HOOK_ARGS_SINCE and self.cfg.get("approvals", "voice") == "voice":
                self._warned_old = True
                state["activity"]("Claude Code is too old to ask for approvals. Update it with: claude update")
        if kind == "assistant":
            content = (obj.get("message") or {}).get("content") or []
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    state["activity"](describe_tool(b.get("name", ""), b.get("input")))
            texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
            text = " ".join(t for t in texts if t).strip()
            return text or None
        if kind == "result":
            if obj.get("is_error"):
                problems = obj.get("errors") if isinstance(obj.get("errors"), list) else []
                state["error"] = (obj.get("result") or "; ".join(str(p) for p in problems)
                                  or obj.get("subtype") or "error")
            # The final result repeats the last assistant text; keep it only if nothing streamed.
            elif not state["spoken"] and isinstance(obj.get("result"), str):
                state["final"] = obj["result"]
        return None
