"""Computer use: let an agent read the screen and work apps with its own cursor, via Cua Driver.

Cua Driver (https://github.com/trycua/cua, MIT) is a local MCP server (`cua-driver mcp`) that reads
apps through the OS accessibility tree and screenshots, and clicks / types into them. Its default
"background" delivery leaves the user's own mouse and focused window alone and draws a separate
agent cursor. Some targets (browser page content, Electron apps, terminals, covered windows) need
"foreground" delivery, which briefly takes over the real mouse and keyboard.

HeyAgent's part:
  * hand the MCP server to Claude Code (`--mcp-config`), only when `[computer_use] enabled = true`
  * sort every call into read (runs without asking), act (asks out loud) and takeover (asks out
    loud every time; "yes, always" never covers it)
  * turn calls into short spoken requests like "click Save in Notepad"
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

SERVER = "cua"
TOOL_PREFIX = f"mcp__{SERVER}__"

READ, ACT, TAKEOVER = "read", "act", "takeover"

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "command": "cua-driver",
    "args": ["mcp"],
    "env": {},
}

PROMPT = (
    "You can see and use the apps on the user's computer through the cua tools. Read the screen with "
    "get_window_state, get_desktop_state or zoom, and act on elements by element_token. Always use "
    'delivery_mode "background" so the user keeps their own mouse and keyboard; only retry an action '
    'with delivery_mode "foreground" when the tool says background_unavailable. Every click and keystroke '
    "is approved by the user out loud, so batch the steps you already know into one call and say in a few "
    "words what you are about to do."
)

# Tools that only look. Everything not listed (and not matching the read prefixes) asks first.
_READ_TOOLS = {
    "zoom", "screenshot", "verify_state", "status", "doctor", "describe", "get_guide", "start_session",
    "end_session", "check_permissions", "move_cursor", "set_agent_cursor_enabled", "set_agent_cursor_motion",
    "set_agent_cursor_theme", "history_status", "history_query",
}
_READ_PREFIXES = ("get_", "list_", "describe", "browser_get", "check_")

_VERBS = {
    "click": "click", "left_click": "click", "double_click": "double-click", "right_click": "right-click",
    "type_text": "type", "type": "type", "set_value": "fill in", "press_key": "press", "hotkey": "press",
    "key": "press", "scroll": "scroll", "drag": "drag", "mouse_drag": "drag", "launch_app": "open",
    "invoke_menu": "use the menu", "run_script": "run a script on your screen", "run_steps": "do",
    "bring_to_front": "bring a window to the front", "browser_navigate": "open a page in the browser",
    "browser_click": "click", "browser_type": "type", "browser_prepare": "attach to your browser",
    "start_recording": "start recording the screen", "stop_recording": "stop recording the screen",
    "mouse_button_down": "hold the mouse button", "close_window": "close a window",
}


def settings(cfg: dict[str, Any] | None) -> dict[str, Any]:
    return {**DEFAULTS, **(cfg or {})}


def enabled(cfg: dict[str, Any] | None) -> bool:
    return bool(settings(cfg).get("enabled"))


def is_computer_tool(name: str) -> bool:
    return (name or "").startswith(TOOL_PREFIX)


def driver_path(cfg: dict[str, Any] | None) -> str | None:
    return shutil.which(str(settings(cfg)["command"]))


def write_mcp_config(cfg: dict[str, Any] | None, folder: Path) -> Path:
    """A Claude Code --mcp-config file with the Cua Driver server (merged with the user's own servers)."""
    s = settings(cfg)
    server: dict[str, Any] = {"type": "stdio", "command": driver_path(cfg) or str(s["command"]),
                              "args": [str(a) for a in s.get("args", [])]}
    if s.get("env"):
        server["env"] = {str(k): str(v) for k, v in s["env"].items()}
    f = folder / "computer-use-mcp.json"
    text = json.dumps({"mcpServers": {SERVER: server}}, indent=2)
    if not f.exists() or f.read_text(encoding="utf-8") != text:
        f.write_text(text, encoding="utf-8")
    return f


# ------------------------------------------------------------------ classification
def _walk(value: Any):
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from _walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v)


def _takes_over(inp: Any) -> bool:
    """Foreground delivery or desktop-wide input uses the user's real mouse / keyboard."""
    for d in _walk(inp):
        if str(d.get("delivery_mode", "")).lower() == "foreground":
            return True
        target = d.get("target")
        if isinstance(target, dict) and str(target.get("kind", "")).lower() == "desktop":
            return True
        if d.get("grant") == "existing-profile":
            return True
    return False


def _is_read_tool(tool: str) -> bool:
    return tool in _READ_TOOLS or tool.startswith(_READ_PREFIXES)


def _steps(tool: str, inp: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The individual actions inside one call, as (tool, args) pairs."""
    if tool == "run_steps":
        out = []
        for s in inp.get("steps") or []:
            if isinstance(s, dict):
                out.append((str(s.get("tool") or s.get("action") or ""), s.get("args") or s.get("arguments") or {}))
        return out
    if tool == "computer":  # packed tool: {"view": N, "actions": [...]}
        out = []
        for a in inp.get("actions") or []:
            if not isinstance(a, dict):
                continue
            name = a.get("action") or a.get("type") or a.get("tool")
            if not name:
                name = next((k for k in a if k not in ("args", "arguments")), "")
                args = a.get(name) if isinstance(a.get(name), dict) else a
            else:
                args = a.get("args") or a.get("arguments") or a
            out.append((str(name), args if isinstance(args, dict) else {}))
        return out
    if tool in ("browser", "recording"):  # packed: {"action": "<tool>", "arguments": {...}}
        return [(str(inp.get("action") or ""), inp.get("arguments") or {})]
    return [(tool, inp)]


def classify(tool_name: str, tool_input: dict[str, Any] | None) -> str:
    """READ (no question), ACT (ask once, "always" allowed) or TAKEOVER (ask every time)."""
    tool = tool_name[len(TOOL_PREFIX):] if is_computer_tool(tool_name) else tool_name
    inp = tool_input or {}
    if _takes_over(inp):
        return TAKEOVER
    if tool == "apps":
        return ACT if inp.get("launch") else READ
    if tool == "computer":
        return ACT if inp.get("actions") else READ  # {} = screenshot, {"stop": true} = let go
    steps = _steps(tool, inp)
    if tool in ("browser", "recording", "run_steps"):
        return READ if steps and all(_is_read_tool(t) for t, _ in steps) else ACT
    return READ if _is_read_tool(tool) else ACT


def _quote(text: Any, limit: int = 40) -> str:
    s = " ".join(str(text or "").split())
    if len(s) > limit:
        s = s[: limit - 1] + "…"
    return f'"{s}"'


def _phrase(tool: str, args: dict[str, Any]) -> str:
    verb = _VERBS.get(tool, tool.replace("_", " ") if tool else "use the computer")
    if tool in ("type_text", "type", "browser_type", "set_value"):
        text = args.get("text") if args.get("text") is not None else args.get("value")
        return f"{verb} {_quote(text)}" if text is not None else verb
    if tool in ("press_key", "hotkey", "key"):
        keys = args.get("keys") or args.get("key") or args.get("combo") or args.get("text")
        if isinstance(keys, list):
            keys = "+".join(map(str, keys))
        return f"{verb} {keys}" if keys else verb
    if tool == "launch_app":
        app = args.get("name") or args.get("bundle_id") or args.get("aumid") or args.get("path")
        return f"open {app}" if app else "open an app"
    if tool == "browser_navigate" and args.get("url"):
        return f"open {args['url']}"
    if tool == "invoke_menu":
        path = args.get("path") or args.get("menu_path")
        if isinstance(path, list):
            path = " > ".join(map(str, path))
        return f"use the menu {path}" if path else verb
    label = args.get("label") or args.get("name") or args.get("title") or args.get("query")
    if tool in ("click", "left_click", "double_click", "right_click", "browser_click") and label:
        return f"{verb} {_quote(label)}"
    return verb


def _join(parts: list[str]) -> str:
    parts = [p for i, p in enumerate(parts) if p and p not in parts[:i]]
    if len(parts) > 3:
        parts = parts[:3] + [f"{len(parts) - 3} more steps"]
    if len(parts) <= 1:
        return parts[0] if parts else "use your computer"
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def describe(tool_name: str, tool_input: dict[str, Any] | None) -> str:
    """A short spoken request: 'click "Save", type "hello" and press ctrl+s'."""
    tool = tool_name[len(TOOL_PREFIX):] if is_computer_tool(tool_name) else tool_name
    inp = tool_input or {}
    if tool == "apps":
        return f"open {inp['launch']}" if inp.get("launch") else "look at your open apps"
    if tool == "computer" and not inp.get("actions"):
        return "let go of the app" if inp.get("stop") else "look at your screen"
    if _is_read_tool(tool) and tool not in ("run_steps",):
        return "look at your screen"
    request = _join([_phrase(t, a) for t, a in _steps(tool, inp)])
    if classify(tool_name, inp) == TAKEOVER:
        return f"take over your mouse and keyboard for a moment to {request}"
    return request


def activity(tool_name: str, tool_input: dict[str, Any] | None) -> str:
    """TUI activity line, e.g. 'On your screen: click "Save"'."""
    return f"On your screen: {describe(tool_name, tool_input)}"
