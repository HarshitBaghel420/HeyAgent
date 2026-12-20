"""What the bubble shows, worked out from the daemon's events. No GUI code here, so it is easy to test."""

from __future__ import annotations

import time
from typing import Any

from heyagent.agents.activity import as_request

TYPE_COLORS = {
    "claude-code": "#e07a5f",
    "anthropic": "#e07a5f",
    "codex": "#10b981",
    "gemini": "#4f8df7",
    "opencode": "#f5b83d",
    "cline": "#a78bfa",
}
FALLBACK = ["#f472b6", "#22d3ee", "#fb923c", "#84cc16", "#e879f9"]
AMBER = "#fbbf24"
HEARING_MAX_S = 12.0  # stop showing "hearing you" if no end of speech ever arrives
GREY = "#7c8aa5"

# Agent type -> icon in heyagent/bubble/icons.py
TYPE_ICONS = {
    "claude-code": "claude",
    "anthropic": "claude",
    "codex": "codex",
    "gemini": "gemini",
    "opencode": "opencode",
    "cline": "cline",
}

STATE_LABEL = {
    "idle": "Sleeping",
    "listening": "Listening",
    "hearing": "Hearing you",
    "thinking": "Thinking",
    "speaking": "Speaking",
    "approval": "Needs your OK",
    "muted": "Muted",
    "offline": "HeyAgent isn't running",
}


def agent_color(info: dict[str, Any], index: int = 0) -> str:
    return info.get("color") or TYPE_COLORS.get(info.get("type", ""), FALLBACK[index % len(FALLBACK)])


class BubbleModel:
    def __init__(self) -> None:
        self.agents: list[dict[str, Any]] = []
        self.selected = ""
        self.active: str | None = None
        self.state = "offline"
        self.muted = False
        self.connected = False
        self.hearing = False
        self.hearing_at = 0.0
        self.level = 0.0
        self.caption = ""
        self.approval: dict[str, Any] | None = None
        self.switched_at = 0.0  # when the agent last changed, for the strip of agents

    # ------------------------------------------------------------------ daemon link
    def connect(self, hello: dict[str, Any]) -> None:
        self.connected = True
        self.agents = list(hello.get("agents", []))
        self.selected = hello.get("selected") or (self.agents[0]["name"] if self.agents else "")
        self.active = hello.get("active")
        self.state = hello.get("state", "idle")
        self.muted = bool(hello.get("muted"))
        pending = hello.get("approval")
        self.approval = {"type": "approval", **pending} if pending else None

    def disconnect(self) -> None:
        self.connected = False
        self.state = "offline"
        self.approval = None
        self.caption = ""

    def apply(self, ev: dict[str, Any]) -> None:
        t = ev.get("type")
        if t == "level":
            self.level = float(ev.get("value", 0.0))
            return
        if ev.get("replay") and t not in ("state", "snapshot"):
            return  # old history the daemon sends on connect: not happening now
        if t == "state":
            before = self.focus
            self.state = ev.get("state", self.state)
            self.active = ev.get("agent")
            self.muted = bool(ev.get("muted"))
            if ev.get("selected"):
                self.selected = ev["selected"]
            if self.state not in ("listening", "idle"):
                self.hearing = False
            if self.state != "speaking":
                self.caption = ""
            if self.focus != before and not ev.get("replay"):
                self.switched_at = time.monotonic()
        elif t == "snapshot":
            by_name = {a["name"]: a for a in ev.get("agents", [])}
            if by_name:
                self.agents = [by_name.get(a["name"], a) for a in self.agents] or list(by_name.values())
        elif t == "speaking":
            self.caption = ev.get("text", "")
        elif t in ("user_speaking", "barge_in"):
            # Also while sleeping: you see the mic hears you before the wake word is checked.
            self.hearing = True
            self.hearing_at = time.monotonic()
            self.caption = ""
        elif t in ("ignored", "wake", "sleep") or (t == "transcript" and ev.get("role") == "user"):
            self.hearing = False
        elif t == "approval":
            self.approval = ev
        elif t == "approval_result":
            if self.approval and self.approval.get("id") == ev.get("id"):
                self.approval = None

    # ------------------------------------------------------------------ what to draw
    @property
    def focus(self) -> str:
        return self.active or self.selected

    def info(self, name: str | None = None) -> dict[str, Any]:
        name = name if name is not None else self.focus
        for a in self.agents:
            if a["name"] == name:
                return a
        return {"name": name or "agent", "label": name or "agent", "type": ""}

    def color(self, name: str | None = None) -> str:
        name = name if name is not None else self.focus
        for i, a in enumerate(self.agents):
            if a["name"] == name:
                return agent_color(a, i)
        return GREY

    def icon(self, name: str | None = None) -> str:
        return TYPE_ICONS.get(self.info(name).get("type", ""), "claude")

    def label(self, name: str | None = None) -> str:
        info = self.info(name)
        return info.get("label") or info.get("name") or "agent"

    @property
    def effective_state(self) -> str:
        if not self.connected:
            return "offline"
        if self.approval:
            return "approval"
        if self.muted:
            return "muted"
        if self.state in ("listening", "idle") and self.hearing:
            if time.monotonic() - self.hearing_at < HEARING_MAX_S:
                return "hearing"
            self.hearing = False
        return self.state

    @property
    def display_color(self) -> str:
        return AMBER if self.effective_state == "approval" else self.color()

    @property
    def expanded(self) -> bool:
        """The cloud stretches into a pill when there's something to read."""
        state = self.effective_state
        return state == "approval" or (state == "speaking" and bool(self.caption))

    def strip_visible(self, now: float | None = None, seconds: float = 1.8) -> bool:
        now = time.monotonic() if now is None else now
        return len(self.agents) > 1 and now - self.switched_at < seconds

    def pill_text(self) -> tuple[str, str]:
        """(small title, main line) for the pill."""
        if self.effective_state == "approval" and self.approval:
            who = self.approval.get("label") or self.label(self.approval.get("agent"))
            summary = self.approval.get("summary") or f"use {self.approval.get('tool') or 'a tool'}"
            return f"{who} wants to".upper(), f"{as_request(str(summary))}?"
        return f"{self.label()} · speaking".upper(), self.caption

    # ------------------------------------------------------------------ switching
    def cycle(self, step: int) -> list[dict[str, Any]]:
        """Commands that move to the next (step=1) or previous (step=-1) agent.

        In a call, the call moves to the new agent, so you keep talking without saying its name.
        Otherwise it only changes which agent "talk" and typed messages go to.
        """
        names = [a["name"] for a in self.agents]
        if not names:
            return []
        cur = self.focus if self.focus in names else names[0]
        target = names[(names.index(cur) + step) % len(names)]
        if target == cur:
            return []
        self.selected = target
        self.switched_at = time.monotonic()
        if self.active:
            self.active = target
            return [{"cmd": "select", "agent": target}, {"cmd": "talk", "agent": target}]
        return [{"cmd": "select", "agent": target}]

    def click(self) -> list[dict[str, Any]]:
        """A click on the cloud: interrupt while speaking, otherwise start talking to the agent."""
        state = self.effective_state
        if state == "offline":
            return []
        if state == "speaking":
            return [{"cmd": "stop"}]
        if state in ("listening", "hearing", "thinking"):
            return []
        return [{"cmd": "talk", "agent": self.focus}]
