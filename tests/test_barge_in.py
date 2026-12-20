"""Talking over the agent stops it, and the rest of that reply stays quiet."""

import threading
import time
from types import SimpleNamespace

import numpy as np

from tests_helpers import make_engine


class ListMic:
    """A microphone that plays back a list of frame loudness values, then goes quiet."""

    def __init__(self, levels, frame=480):
        self.frames = [np.full(frame, lv, np.float32) * np.where(np.arange(frame) % 2, 1, -1) for lv in levels]
        self.done = threading.Event()

    def start(self):
        pass

    def stop(self):
        pass

    def read(self, timeout=0.1):
        if self.frames:
            return self.frames.pop(0)
        self.done.set()
        time.sleep(0.01)
        return None


class Playing:
    """Stands in for the player: 'busy' for as long as the test says, and records stops."""

    def __init__(self):
        self.playing = threading.Event()
        self.stops = 0

    def play(self, audio, sr):
        return True

    def stop(self):
        self.stops += 1


def run_loop(monkeypatch, tmp_path, fake_cli, levels):
    engine, bus, _ = make_engine(monkeypatch, tmp_path, fake_cli)
    player = Playing()
    player.playing.set()  # our voice is playing the whole time
    engine.player = engine.speaker.player = player
    mic = ListMic(levels)
    monkeypatch.setattr("heyagent.engine.Microphone", lambda *a, **k: mic)
    engine.audio_enabled = True
    engine.active = "claude"
    engine._last_activity = time.monotonic() + 999
    events = []
    bus.subscribe(lambda ev: events.append(ev))
    engine._on_utterance = lambda audio: None
    t = threading.Thread(target=engine.run, daemon=True)
    t.start()
    assert mic.done.wait(10)
    engine.stop()
    t.join(5)
    return engine, player, [e["type"] for e in events]


def test_voice_over_quiet_echo_interrupts(monkeypatch, tmp_path, fake_cli):
    # Headphones: almost no echo, then the user talks at a normal level.
    _, player, types = run_loop(monkeypatch, tmp_path, fake_cli, [0.004] * 40 + [0.05] * 15 + [0.004] * 40)
    assert "barge_in" in types
    assert player.stops >= 1


def test_steady_speaker_echo_does_not_interrupt(monkeypatch, tmp_path, fake_cli):
    # Loud speakers: our own voice comes back at a steady level; that alone must not interrupt.
    _, player, types = run_loop(monkeypatch, tmp_path, fake_cli, [0.03] * 120)
    assert "barge_in" not in types


def test_voice_over_loud_echo_still_interrupts(monkeypatch, tmp_path, fake_cli):
    _, _, types = run_loop(monkeypatch, tmp_path, fake_cli, [0.03] * 60 + [0.25] * 15 + [0.03] * 30)
    assert "barge_in" in types


def test_short_echo_peak_does_not_interrupt(monkeypatch, tmp_path, fake_cli):
    levels = [0.02] * 60 + [0.2] * 3 + [0.02] * 60  # a 90 ms peak in our own voice
    _, _, types = run_loop(monkeypatch, tmp_path, fake_cli, levels)
    assert "barge_in" not in types


def test_rest_of_reply_is_hushed_after_interrupt(monkeypatch, tmp_path, fake_cli):
    engine, bus, fake_tts = make_engine(monkeypatch, tmp_path, fake_cli)
    said = []
    engine.speaker.say = lambda text, voice=None: said.append(text)
    engine.speaker.feed = lambda text, voice=None: said.append(text)
    engine.speaker.flush = lambda voice=None: said.append("<flush>")

    def ask(text, on_chunk, on_activity):
        on_chunk("First sentence. ")
        engine._hush()  # the user talks over it here
        on_chunk("Second sentence that should not be spoken. ")
        return "First sentence. Second sentence that should not be spoken."

    agent = SimpleNamespace(name="claude", ask=ask, session_id=None, label="Claude Code")
    engine._run_turn(agent, "hi")
    assert said == ["First sentence. "]
    # The next turn speaks normally again.
    said.clear()
    engine._run_turn(SimpleNamespace(name="claude", session_id=None, label="Claude Code",
                                     ask=lambda t, on_chunk, on_activity: (on_chunk("Hello. "), "Hello.")[1]), "again")
    assert said == ["Hello. ", "<flush>"]


def test_stop_command_hushes_too(monkeypatch, tmp_path, fake_cli):
    engine, _, _ = make_engine(monkeypatch, tmp_path, fake_cli)
    engine._turn_seq = 4
    engine._handle_command({"cmd": "stop"})
    assert engine._hushed_turn == 4
