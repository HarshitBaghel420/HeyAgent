"""Talk to Claude through the Claude API directly (pay per use). History is kept locally."""

from __future__ import annotations

import json
import os
from typing import Any

from heyagent import paths
from heyagent.agents.base import Agent, AgentError, ChunkCallback


class AnthropicAgent(Agent):
    type_name = "anthropic"

    def __init__(self, name, cfg, sessions) -> None:
        super().__init__(name, cfg, sessions)
        self.model = cfg.get("model", "claude-opus-5-5")
        self.effort = cfg.get("effort", "low")  # low effort keeps voice replies snappy
        self.max_history = int(cfg.get("max_history_messages", 40))
        self._client = None
        self._stream = None

    def _history_file(self):
        return paths.data_dir() / f"history-{self.name}.json"

    def _load(self) -> list[dict[str, Any]]:
        f = self._history_file()
        if f.exists():
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return []
        return []

    def _save(self, messages: list[dict[str, Any]]) -> None:
        self._history_file().write_text(json.dumps(messages[-self.max_history :]), encoding="utf-8")

    def new_session(self) -> None:
        super().new_session()
        self._history_file().unlink(missing_ok=True)

    def check(self) -> tuple[bool, str]:
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False, "pip install 'hey-agent[anthropic]'"
        if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
            return True, "no ANTHROPIC_API_KEY set (an `ant auth login` profile also works)"
        return True, "ok"

    def ask(self, text: str, on_chunk: ChunkCallback | None = None, on_activity=None) -> str:  # noqa: ANN001
        try:
            import anthropic
        except ImportError as e:
            raise AgentError("Install the API extra: pip install 'hey-agent[anthropic]'") from e
        if self._client is None:
            self._client = anthropic.Anthropic()
        messages = self._load()
        # Keep history starting on a user turn.
        while messages and messages[0].get("role") != "user":
            messages.pop(0)
        messages.append({"role": "user", "content": text})
        parts: list[str] = []
        try:
            with self._client.messages.stream(
                model=self.model,
                max_tokens=2048,
                system=self.prompt,
                messages=messages,
                output_config={"effort": self.effort},
            ) as stream:
                self._stream = stream
                for delta in stream.text_stream:
                    parts.append(delta)
                    if on_chunk:
                        on_chunk(delta)
                final = stream.get_final_message()
        except anthropic.APIError as e:
            raise AgentError(f"Claude API error: {e}") from e
        finally:
            self._stream = None
        if final.stop_reason == "refusal":
            reply = "Sorry, I can't help with that one."
            if on_chunk and not parts:
                on_chunk(reply)
        else:
            reply = "".join(parts).strip()
        messages.append({"role": "assistant", "content": final.content and [b.model_dump() for b in final.content] or reply})
        self._save(messages)
        self.sessions.set(self.name, f"local:{self.name}")
        self.sessions.bump(self.name)
        return reply

    def cancel(self) -> None:
        stream = self._stream
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
