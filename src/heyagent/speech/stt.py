"""Speech-to-text backends. Local faster-whisper by default; OpenAI as a paid cloud option."""

from __future__ import annotations

import io
import threading
import time
import wave
from typing import Any

import numpy as np


class STT:
    name = "base"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        raise NotImplementedError

    def maybe_unload(self) -> None:
        pass


class FasterWhisperSTT(STT):
    name = "faster-whisper"

    def __init__(self, model: str = "base.en", device: str = "cpu", compute_type: str = "int8",
                 language: str | None = "en", unload_after_idle_s: float = 600) -> None:
        self.model_name = model
        self.device = device
        self.compute_type = compute_type
        self.language = language or None
        self.unload_after_idle_s = unload_after_idle_s
        self._model: Any = None
        self._last_used = 0.0
        self._lock = threading.Lock()

    def _load(self) -> Any:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as e:
                raise RuntimeError("faster-whisper is not installed: pip install 'hey-agent[local]'") from e
            self._model = WhisperModel(self.model_name, device=self.device, compute_type=self.compute_type)
        return self._model

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        if sample_rate != 16000:
            audio = resample(audio, sample_rate, 16000)
        with self._lock:
            model = self._load()
            segments, _ = model.transcribe(
                audio.astype(np.float32),
                language=self.language,
                beam_size=1,
                vad_filter=False,
                condition_on_previous_text=False,
                without_timestamps=True,
            )
            text = " ".join(s.text.strip() for s in segments).strip()
            self._last_used = time.monotonic()
        return clean_transcript(text)

    def maybe_unload(self) -> None:
        """Free the model's RAM after a long idle; it reloads in a second or two when needed."""
        if self._model is not None and self.unload_after_idle_s > 0:
            if time.monotonic() - self._last_used > self.unload_after_idle_s:
                with self._lock:
                    self._model = None


class OpenAISTT(STT):
    name = "openai"

    def __init__(self, model: str = "gpt-4o-mini-transcribe", language: str | None = "en") -> None:
        try:
            from openai import OpenAI
        except ImportError as e:
            raise RuntimeError("pip install 'hey-agent[openai]' and set OPENAI_API_KEY") from e
        self.client = OpenAI()
        self.model = model
        self.language = language

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        buf = io.BytesIO()
        write_wav(buf, audio, sample_rate)
        kwargs: dict[str, Any] = {"model": self.model, "file": ("speech.wav", buf.getvalue(), "audio/wav")}
        if self.language:
            kwargs["language"] = self.language
        result = self.client.audio.transcriptions.create(**kwargs)
        return clean_transcript(getattr(result, "text", "") or "")


# Whisper sometimes "hears" these in silence or noise.
_HALLUCINATIONS = {
    "you", "thank you.", "thanks for watching!", "thanks for watching.", "bye.", ".", "",
    "thank you for watching.", "[blank_audio]", "(silence)", "[music]",
}


def clean_transcript(text: str) -> str:
    t = " ".join(text.split())
    if t.lower() in _HALLUCINATIONS:
        return ""
    return t


def write_wav(f, audio: np.ndarray, sample_rate: int) -> None:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
    with wave.open(f, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())


def resample(audio: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or audio.size == 0:
        return audio.astype(np.float32)
    n = int(round(audio.size * dst / src))
    x_old = np.linspace(0, 1, audio.size, endpoint=False)
    x_new = np.linspace(0, 1, n, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def build_stt(cfg: dict[str, Any], wake: bool = False) -> STT:
    s = cfg["stt"]
    if s["backend"] == "openai" and not wake:
        return OpenAISTT(s.get("openai_model", "gpt-4o-mini-transcribe"), s.get("language"))
    if s["backend"] not in ("faster-whisper", "openai"):
        raise ValueError(f"Unknown stt.backend '{s['backend']}'")
    # Wake-word spotting always runs locally so idle listening never costs money.
    return FasterWhisperSTT(
        s["wake_model"] if wake else s["model"],
        s.get("device", "cpu"),
        s.get("compute_type", "int8"),
        s.get("language"),
        s.get("unload_after_idle_s", 600),
    )
