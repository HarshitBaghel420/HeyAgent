"""Wake word detection: "Hey Claude", "Hey Codex", "Hey Gemini"...

Two engines:
- whisper (default): after the VAD hears an utterance, a tiny local Whisper model transcribes it and
  we look for "hey <agent>" at the start. Free, offline, works for any name, and idles at ~0% CPU.
- openwakeword: a tiny always-on neural detector. Lower latency, but needs one trained model per
  wake word (see README), and uses a little CPU continuously.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

_WORD = re.compile(r"[a-z0-9']+")


def normalize(text: str) -> list[str]:
    return _WORD.findall(text.lower().replace("’", "'"))


@dataclass
class WakeMatch:
    agent: str
    remainder: str


def _similar(a: str, b: str) -> bool:
    if a == b:
        return True
    if len(a) < 4 or len(b) < 4:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def match_wake(
    text: str,
    wake_words: dict[str, list[str]],
    greetings: list[str] | None = None,
    require_greeting: bool = True,
    search_words: int = 4,
) -> WakeMatch | None:
    """Find "<greeting> <wake word>" near the start of `text`.

    Returns the agent name and whatever was said after the wake word, with original casing.
    """
    greetings = [g.lower() for g in (greetings or ["hey", "hi", "hello", "okay", "ok", "yo"])]
    raw_tokens = list(_WORD.finditer(text.lower().replace("’", "'")))
    tokens = [m.group(0) for m in raw_tokens]
    if not tokens:
        return None
    for i, tok in enumerate(tokens[:search_words]):
        for agent, words in wake_words.items():
            for w in words:
                w_tokens = normalize(w)
                n = len(w_tokens)
                cand = tokens[i : i + n]
                if len(cand) != n:
                    continue
                if not all(_similar(c, t) for c, t in zip(cand, w_tokens)):
                    continue
                prev = tokens[:i]
                if require_greeting and not any(p in greetings for p in prev):
                    continue
                end_idx = i + n
                if end_idx < len(raw_tokens):
                    remainder = text[raw_tokens[end_idx].start() :]
                else:
                    remainder = ""
                remainder = remainder.strip(" ,.!?;:-")
                return WakeMatch(agent, remainder)
    return None


def is_end_phrase(text: str, phrases: list[str]) -> bool:
    words = " ".join(normalize(text))
    if not words:
        return False
    for p in phrases:
        p_norm = " ".join(normalize(p))
        if words == p_norm or words.endswith(" " + p_norm) and len(words.split()) <= len(p_norm.split()) + 2:
            return True
    return False


class OpenWakeWordDetector:
    """Wraps openWakeWord. models maps agent name -> model path or built-in name (e.g. 'hey_jarvis')."""

    CHUNK = 1280  # 80 ms at 16 kHz, what openWakeWord expects

    def __init__(self, models: dict[str, str], threshold: float = 0.5) -> None:
        try:
            import openwakeword
            from openwakeword.model import Model
        except ImportError as e:
            raise RuntimeError("openWakeWord is not installed: pip install 'hey-agent[local]'") from e
        if not models:
            raise RuntimeError(
                "wake.engine = 'openwakeword' needs [wake.openwakeword_models], e.g. { claude = 'hey_claude.onnx' }"
            )
        try:
            openwakeword.utils.download_models()
        except Exception:
            pass
        self.threshold = threshold
        self._key_to_agent: dict[str, str] = {}
        specs: list[str] = []
        for agent, spec in models.items():
            specs.append(spec)
            key = Path(spec).stem if spec.endswith((".onnx", ".tflite")) else spec
            self._key_to_agent[key] = agent
        framework = "onnx" if any(s.endswith(".onnx") for s in specs) or True else "tflite"
        self.model = Model(wakeword_models=specs, inference_framework=framework)
        self._buf = np.zeros(0, dtype=np.int16)

    def feed(self, frame: np.ndarray) -> str | None:
        if frame.dtype != np.int16:
            frame = (np.clip(frame, -1, 1) * 32767).astype(np.int16)
        self._buf = np.concatenate([self._buf, frame])
        hit: str | None = None
        while len(self._buf) >= self.CHUNK:
            chunk, self._buf = self._buf[: self.CHUNK], self._buf[self.CHUNK :]
            scores: dict[str, Any] = self.model.predict(chunk)
            for key, score in scores.items():
                if score >= self.threshold:
                    agent = self._key_to_agent.get(key)
                    if agent is None:
                        for k, a in self._key_to_agent.items():
                            if k in key or key in k:
                                agent = a
                    if agent:
                        hit = agent
        if hit:
            self.model.reset()
        return hit
