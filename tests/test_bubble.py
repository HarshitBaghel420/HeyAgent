import os
import time

import pytest

from heyagent.bubble import hotkey
from heyagent.bubble.icons import ICONS, svg
from heyagent.bubble.model import AMBER, BubbleModel, TYPE_ICONS

AGENTS = [
    {"name": "claude", "label": "Claude Code", "type": "claude-code"},
    {"name": "codex", "label": "Codex", "type": "codex"},
    {"name": "gemini", "label": "Gemini", "type": "gemini"},
]


def model(**hello):
    m = BubbleModel()
    m.connect({"agents": AGENTS, "selected": "claude", "state": "idle", **hello})
    return m


def test_offline_until_connected():
    m = BubbleModel()
    assert m.effective_state == "offline"
    assert m.click() == []
    m.connect({"agents": AGENTS, "selected": "codex", "state": "idle"})
    assert m.effective_state == "idle"
    assert m.color() == "#10b981" and m.icon() == "codex"


def test_cycle_selects_next_and_wraps():
    m = model()
    assert m.cycle(1) == [{"cmd": "select", "agent": "codex"}]
    assert m.cycle(1) == [{"cmd": "select", "agent": "gemini"}]
    assert m.cycle(1) == [{"cmd": "select", "agent": "claude"}]
    assert m.cycle(-1) == [{"cmd": "select", "agent": "gemini"}]
    assert m.strip_visible()


def test_cycle_in_a_call_moves_the_call():
    m = model(state="listening", active="claude")
    cmds = m.cycle(1)
    assert cmds == [{"cmd": "select", "agent": "codex"}, {"cmd": "talk", "agent": "codex"}]
    assert m.focus == "codex"


def test_cycle_with_one_agent_does_nothing():
    m = BubbleModel()
    m.connect({"agents": AGENTS[:1], "selected": "claude"})
    assert m.cycle(1) == []
    assert not m.strip_visible()


def test_states_from_events():
    m = model()
    m.apply({"type": "state", "state": "listening", "agent": "gemini", "selected": "gemini"})
    assert m.effective_state == "listening" and m.color() == "#4f8df7"
    m.apply({"type": "user_speaking"})
    assert m.effective_state == "hearing"
    m.apply({"type": "state", "state": "speaking", "agent": "gemini"})
    assert not m.expanded  # nothing to read yet
    m.apply({"type": "speaking", "text": "All done."})
    assert m.expanded and m.pill_text() == ("GEMINI · SPEAKING", "All done.")
    assert m.click() == [{"cmd": "stop"}]
    m.apply({"type": "state", "state": "idle", "agent": None})
    assert not m.expanded and m.caption == ""
    assert m.click() == [{"cmd": "talk", "agent": "gemini"}]


def test_approval_turns_amber_and_clears():
    m = model()
    m.apply({"type": "approval", "id": "a1", "agent": "claude", "label": "Claude Code", "summary": "Run: npm test"})
    assert m.effective_state == "approval" and m.display_color == AMBER and m.expanded
    title, line = m.pill_text()
    assert title == "CLAUDE CODE WANTS TO" and line.endswith("npm test?")
    m.apply({"type": "approval_result", "id": "a1", "decision": "allow"})
    assert m.effective_state == "idle"


def test_pending_approval_in_hello_and_replays_ignored():
    m = model(approval={"id": "x", "agent": "claude", "summary": "Edit a.py"})
    assert m.effective_state == "approval"
    m2 = model()
    m2.apply({"type": "approval", "id": "old", "replay": True})
    assert m2.approval is None
    m2.apply({"type": "state", "state": "thinking", "agent": "codex", "replay": True})
    assert m2.effective_state == "thinking" and not m2.strip_visible()


def test_muted_and_disconnect():
    m = model(muted=True)
    assert m.effective_state == "muted"
    m.disconnect()
    assert m.effective_state == "offline"


def test_switch_from_another_app_shows_strip():
    m = model()
    m.apply({"type": "state", "state": "idle", "agent": None, "selected": "codex"})
    assert m.strip_visible(time.monotonic())
    assert not m.strip_visible(time.monotonic() + 10)


@pytest.mark.parametrize("combo,mods,key", [
    ("ctrl+alt+h", {"ctrl", "alt"}, "h"),
    ("Ctrl + Alt + Shift + H", {"ctrl", "alt", "shift"}, "h"),
    ("cmd+option+space", {"win", "alt"}, "space"),
])
def test_parse_hotkeys(combo, mods, key):
    assert hotkey.parse(combo) == (frozenset(mods), key)


@pytest.mark.parametrize("bad", ["h", "ctrl+alt", "ctrl+a+b", ""])
def test_parse_rejects_bad_combos(bad):
    with pytest.raises(ValueError):
        hotkey.parse(bad)


def test_windows_and_pynput_codes():
    mods, key = hotkey.parse("ctrl+alt+shift+h")
    assert hotkey.windows_vk(key) == 0x48
    assert hotkey.windows_mods(mods) == 0x4000 | 0x1 | 0x2 | 0x4
    assert hotkey.windows_vk("f9") == 0x78 and hotkey.windows_vk("space") == 0x20
    assert hotkey.pynput_combo(mods, key) == "<ctrl>+<alt>+<shift>+h"
    assert hotkey.pretty("alt+ctrl+h") == "Ctrl + Alt + H"


def test_every_agent_type_has_an_svg_icon():
    for name in set(TYPE_ICONS.values()):
        assert name in ICONS
        data = svg(name, "#ffffff").decode()
        assert data.startswith("<svg") and "{ink}" not in data and "#ffffff" in data


def test_bubble_window_renders(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtSvg")
    monkeypatch.setenv("HEYAGENT_HOME", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:  # Qt installed but its system libraries aren't
        pytest.skip(str(e))
    from heyagent import config
    from heyagent.bubble.window import Bubble

    app = QApplication.instance() or QApplication([])
    b = Bubble(config.load())
    b.model.connect({"agents": AGENTS, "selected": "claude", "state": "idle"})
    for ev in ({"type": "state", "state": "listening", "agent": "claude"},
               {"type": "state", "state": "thinking", "agent": "claude"},
               {"type": "speaking", "text": "hello"},
               {"type": "state", "state": "speaking", "agent": "claude"},
               {"type": "approval", "id": "1", "agent": "claude", "summary": "Edit a.py"}):
        b.model.apply(ev)
        for _ in range(8):
            b._last -= 0.1  # pretend frames are 100 ms apart, so animations settle
            b._tick()
        assert not b.grab().isNull()
    assert set(b._buttons) == {"allow", "deny"}
    b.close()
    app.processEvents()


def test_shows_hearing_while_sleeping_until_wake_check_ends():
    m = model()
    m.apply({"type": "user_speaking", "agent": None})
    assert m.effective_state == "hearing"
    m.apply({"type": "ignored", "text": "hello there"})
    assert m.effective_state == "idle"
    m.apply({"type": "user_speaking", "agent": None})
    m.hearing_at -= 60  # no end of speech ever came
    assert m.effective_state == "idle"


def test_barge_in_clears_caption_and_shows_hearing():
    m = model(state="speaking", active="claude")
    m.apply({"type": "speaking", "text": "a long answer"})
    m.apply({"type": "barge_in", "agent": "claude"})
    assert m.caption == "" and not m.expanded
    m.apply({"type": "state", "state": "listening", "agent": "claude"})
    assert m.effective_state == "hearing"
