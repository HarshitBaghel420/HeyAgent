"""Interactive TUI. It attaches to the background daemon, so closing it never stops listening."""

from __future__ import annotations

import threading
import time
from typing import Any

from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, Header, Input, Label, ListItem, ListView, RichLog, Static

from heyagent.control import ControlClient, daemon_running

STATE_STYLE = {
    "idle": ("Idle, say \"Hey <agent>\"", "grey62"),
    "listening": ("Listening", "green"),
    "thinking": ("Thinking", "yellow"),
    "speaking": ("Speaking", "cyan"),
}


def level_bar(value: float, noise: float, width: int = 16) -> str:
    filled = min(width, int(value / 0.08 * width))
    return "▮" * filled + "▯" * (width - filled)


class AgentItem(ListItem):
    def __init__(self, info: dict[str, Any]) -> None:
        super().__init__()
        self.info = info
        self.agent_name = info["name"]

    def compose(self) -> ComposeResult:
        yield Label(self._text(), id="agent-label")

    def _text(self) -> str:
        i = self.info
        dot = "[green]●[/]" if i.get("available") else "[red]●[/]"
        turns = (i.get("session") or {}).get("turns", 0)
        voice = i.get("voice") or "-"
        return f"{dot} [b]{i['label']}[/b]\n   hey {i['wake_words'][0]} · {voice} · {turns} turns"

    def update(self, info: dict[str, Any]) -> None:
        self.info = info
        try:
            self.query_one("#agent-label", Label).update(self._text())
        except Exception:
            pass


class VoiceScreen(ModalScreen[None]):
    BINDINGS = [
        Binding("escape", "dismiss_screen", "Close"),
        Binding("enter", "preview", "Preview", priority=True),
        Binding("s", "set_voice", "Use for agent"),
    ]
    DEFAULT_CSS = """
    VoiceScreen { align: center middle; }
    #voice-box { width: 64; height: 26; border: round $accent; background: $panel; padding: 0 1; }
    #voice-list { height: 1fr; }
    """

    def __init__(self, voices: dict[str, str], agent: str, current: str | None) -> None:
        super().__init__()
        self.voices = voices
        self.agent = agent
        self.current = current

    def compose(self) -> ComposeResult:
        with Vertical(id="voice-box"):
            yield Label(f"[b]Voices for {self.agent}[/b]  Enter: preview · S: use it · Esc: close")
            items = []
            for vid, desc in self.voices.items():
                mark = " [green](current)[/]" if vid == self.current else ""
                item = ListItem(Label(f"{vid:<12} {desc}{mark}"))
                item.voice_id = vid  # type: ignore[attr-defined]
                items.append(item)
            yield ListView(*items, id="voice-list")

    def _selected(self) -> str | None:
        lv = self.query_one("#voice-list", ListView)
        item = lv.highlighted_child
        return getattr(item, "voice_id", None) if item else None

    def action_preview(self) -> None:
        vid = self._selected()
        if vid:
            self.app.send({"cmd": "preview_voice", "agent": self.agent, "voice": vid,
                           "text": f"Hi, I'm {vid.split('_')[-1].title()}. This is how I'd sound on your calls."})

    def action_set_voice(self) -> None:
        vid = self._selected()
        if vid:
            self.app.send({"cmd": "set_voice", "agent": self.agent, "voice": vid})
            self.dismiss(None)

    def action_dismiss_screen(self) -> None:
        self.dismiss(None)


class HeyAgentApp(App):
    TITLE = "HeyAgent"
    SUB_TITLE = "say “Hey Claude”"
    CSS = """
    #side { width: 38; border: round $primary; padding: 0 1; }
    #agents { height: auto; max-height: 60%; }
    #help { color: $text-muted; padding-top: 1; }
    #main { border: round $secondary; }
    #log { height: 1fr; }
    #status { height: 1; padding: 0 1; }
    #partial { height: auto; max-height: 4; color: $text-muted; padding: 0 1; }
    """
    BINDINGS = [
        Binding("ctrl+t", "talk", "Talk"),
        Binding("escape", "stop_speaking", "Interrupt"),
        Binding("ctrl+e", "hangup", "End call"),
        Binding("f2", "mute", "Mute"),
        Binding("ctrl+n", "new_session", "New session"),
        Binding("ctrl+o", "voices", "Voices"),
        Binding("ctrl+x", "shutdown", "Stop daemon"),
        Binding("ctrl+q", "quit", "Close TUI"),
    ]

    def __init__(self, client: ControlClient) -> None:
        super().__init__()
        self.client = client
        self.snapshot: dict[str, Any] = client.hello
        self.selected: str = client.hello.get("selected") or ""
        self.state = client.hello.get("state", "idle")
        self.active: str | None = client.hello.get("active")
        self.muted = bool(client.hello.get("muted"))
        self.level = (0.0, 0.0)
        self.partial = ""

    # ------------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            with Vertical(id="side"):
                yield Label("[b]Agents[/b]")
                yield ListView(*[AgentItem(a) for a in self.snapshot.get("agents", [])], id="agents")
                yield Static(
                    "Say [b]Hey Claude[/b], [b]Hey Codex[/b] or [b]Hey Gemini[/b].\n"
                    "Keep talking, no wake word needed\nuntil you say [i]bye[/i] or go quiet.\n\n"
                    "Ctrl+T talk to selected agent\nEsc interrupt · Ctrl+E end call\n"
                    "Ctrl+O pick a voice · F2 mute\nCtrl+N fresh session\n"
                    "Closing the TUI keeps HeyAgent\nlistening in the background.",
                    id="help",
                )
            with Vertical(id="main"):
                yield RichLog(id="log", wrap=True, markup=True, highlight=False)
                yield Static("", id="partial")
                yield Static("", id="status")
                yield Input(placeholder="Type a message to the selected agent (reply is spoken)", id="input")
        yield Footer()

    def on_mount(self) -> None:
        self._select_in_list(self.selected)
        self._render_status()
        threading.Thread(target=self._reader, daemon=True).start()
        self.query_one("#input", Input).focus()

    # ------------------------------------------------------------- events
    def send(self, obj: dict[str, Any]) -> None:
        try:
            self.client.send(obj)
        except OSError:
            self.notify("Lost connection to HeyAgent", severity="error")

    def _reader(self) -> None:
        try:
            for ev in self.client.events():
                self.call_from_thread(self.handle_event, ev)
        except OSError:
            pass
        self.call_from_thread(self._disconnected)

    def _disconnected(self) -> None:
        self.query_one("#log", RichLog).write("[red]Disconnected from the HeyAgent daemon.[/]")
        self.state = "idle"
        self._render_status()

    def handle_event(self, ev: dict[str, Any]) -> None:
        t = ev.get("type")
        log = self.query_one("#log", RichLog)
        stamp = time.strftime("%H:%M", time.localtime(ev.get("ts", time.time())))
        if t == "level":
            self.level = (ev.get("value", 0.0), ev.get("noise", 0.0))
            self._render_status()
            return
        if t == "state":
            self.state = ev.get("state", self.state)
            self.active = ev.get("agent")
            self.muted = bool(ev.get("muted"))
            if ev.get("selected") and ev["selected"] != self.selected:
                self.selected = ev["selected"]
                self._select_in_list(self.selected)
            self._render_status()
        elif t == "snapshot":
            self.snapshot = ev
            self._refresh_agents()
        elif t == "transcript":
            label = self._label(ev.get("agent"))
            if ev.get("role") == "user":
                log.write(f"[dim]{stamp}[/] [b green]You[/] → {label}: {ev.get('text', '')}")
            else:
                secs = f" [dim]({ev['seconds']}s)[/]" if ev.get("seconds") is not None else ""
                log.write(f"[dim]{stamp}[/] [b cyan]{label}[/]{secs}: {ev.get('text', '')}")
                self.partial = ""
                self.query_one("#partial", Static).update("")
        elif t == "partial":
            self.partial = (self.partial + " " + ev.get("text", "")).strip()[-300:]
            self.query_one("#partial", Static).update(f"[i]{self.partial}[/]")
        elif t == "wake":
            log.write(f"[dim]{stamp}[/] [b magenta]● {ev.get('label')} picked up[/]")
        elif t == "sleep":
            log.write(f"[dim]{stamp} ○ call ended[/]")
        elif t == "barge_in":
            log.write(f"[dim]{stamp} ⏸ interrupted[/]")
        elif t == "ignored" and not ev.get("replay"):
            self.query_one("#partial", Static).update(f"[dim]heard: {ev.get('text', '')}[/]")
        elif t == "error":
            log.write(f"[dim]{stamp}[/] [red]{ev.get('message', '')}[/]")
        elif t == "log":
            log.write(f"[dim]{stamp} {ev.get('message', '')}[/]")

    # ------------------------------------------------------------- helpers
    def _label(self, name: str | None) -> str:
        for a in self.snapshot.get("agents", []):
            if a["name"] == name:
                return a["label"]
        return name or "agent"

    def _refresh_agents(self) -> None:
        lv = self.query_one("#agents", ListView)
        by_name = {a["name"]: a for a in self.snapshot.get("agents", [])}
        for item in lv.children:
            if isinstance(item, AgentItem) and item.agent_name in by_name:
                item.update(by_name[item.agent_name])

    def _select_in_list(self, name: str) -> None:
        lv = self.query_one("#agents", ListView)
        for i, item in enumerate(lv.children):
            if isinstance(item, AgentItem) and item.agent_name == name:
                lv.index = i
        self.query_one("#input", Input).placeholder = f"Type to {self._label(name)} (reply is spoken)"

    def _render_status(self) -> None:
        text, color = STATE_STYLE.get(self.state, (self.state, "white"))
        who = f" · with {self._label(self.active)}" if self.active else ""
        mic = "[red]MUTED[/]" if self.muted else f"mic {level_bar(*self.level)}"
        self.query_one("#status", Static).update(f"[b {color}]● {text}[/]{who}   {mic}")

    @on(ListView.Selected, "#agents")
    def _agent_selected(self, event: ListView.Selected) -> None:
        item = event.item
        if isinstance(item, AgentItem):
            self.selected = item.agent_name
            self.send({"cmd": "select", "agent": self.selected})
            self._select_in_list(self.selected)

    @on(ListView.Highlighted, "#agents")
    def _agent_highlighted(self, event: ListView.Highlighted) -> None:
        item = event.item
        if isinstance(item, AgentItem) and item.agent_name != self.selected:
            self.selected = item.agent_name
            self.send({"cmd": "select", "agent": self.selected})
            self.query_one("#input", Input).placeholder = f"Type to {self._label(self.selected)} (reply is spoken)"

    @on(Input.Submitted, "#input")
    def _typed(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        if text:
            self.send({"cmd": "text", "agent": self.selected, "text": text})

    # ------------------------------------------------------------- actions
    def action_talk(self) -> None:
        self.send({"cmd": "talk", "agent": self.selected})

    def action_stop_speaking(self) -> None:
        self.send({"cmd": "stop"})

    def action_hangup(self) -> None:
        self.send({"cmd": "hangup"})

    def action_mute(self) -> None:
        self.send({"cmd": "mute", "value": not self.muted})

    def action_new_session(self) -> None:
        self.send({"cmd": "new_session", "agent": self.selected})

    def action_voices(self) -> None:
        voices = self.snapshot.get("voices") or {}
        if not voices:
            self.notify("This voice backend has no voice list", severity="warning")
            return
        current = next((a.get("voice") for a in self.snapshot.get("agents", []) if a["name"] == self.selected), None)
        self.push_screen(VoiceScreen(voices, self.selected, current))

    def action_shutdown(self) -> None:
        self.send({"cmd": "shutdown"})
        self.exit()


def run_tui(cfg_path: str | None = None, start: bool = True) -> int:
    if not daemon_running():
        if not start:
            print("HeyAgent is not running. Start it with `heyagent start`.")
            return 1
        from heyagent.daemon import start_background

        print("Starting HeyAgent in the background...")
        start_background(cfg_path)
    client = ControlClient()
    try:
        HeyAgentApp(client).run()
    finally:
        client.close()
    return 0
