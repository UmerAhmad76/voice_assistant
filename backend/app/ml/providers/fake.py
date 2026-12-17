"""Deterministic stand-ins used by tests and the offline demo. They exercise the SAME pipeline code paths as a
real provider (timeouts, fallbacks, retries, clarification); only the audio-to-text step is canned.
Tests steer them via the class-level `canned` / `fail_next` hooks (reset between tests)."""
import hashlib
import io
import math
import os
import struct
import wave

from app.ml.code_switch import segment_by_script
from app.ml.types import LanguageGuess, ProviderError, SttOutput, TtsOutput


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Default demo utterances. The Urdu one is deliberately code-switched (Arabic script + a Latin word).
_DEFAULT_TEXT = {"ur": "مجھے ڈاکٹر سے appointment چاہیے", "en": "I would like to book an appointment"}


class FakeStt:
    canned: dict[str, SttOutput] = {}            # sha256(audio) -> output
    fail_next: list[ProviderError] = []          # exceptions to raise on the next calls (FIFO)
    calls: list[str | None] = []                 # language_hint of each call, for assertions

    def __init__(self, config: dict | None = None) -> None:
        self.config = config or {}

    @classmethod
    def reset(cls) -> None:
        cls.canned, cls.fail_next, cls.calls = {}, [], []

    def transcribe(self, audio_wav: bytes, *, language_hint: str | None) -> SttOutput:
        if os.environ.get("APP_ENV") == "test":
            FakeStt.calls.append(language_hint)
        if FakeStt.fail_next:
            raise FakeStt.fail_next.pop(0)
        canned = FakeStt.canned.get(sha256_hex(audio_wav))
        if canned is not None:
            return canned
        lang = language_hint if language_hint in _DEFAULT_TEXT else "ur"
        text = _DEFAULT_TEXT[lang]
        conf = float(self.config.get("stt_confidence", 0.92))
        return SttOutput(transcript=text, segments=segment_by_script(text, total_ms=2000, confidence=conf),
                         detected_language=lang, language_confidence=0.95, stt_confidence=conf)


class FakeLanguageId:
    canned: dict[str, LanguageGuess] = {}
    calls = 0

    def __init__(self, config: dict | None = None) -> None:
        self.config = config or {}

    @classmethod
    def reset(cls) -> None:
        cls.canned, cls.calls = {}, 0

    def detect(self, audio_wav: bytes) -> LanguageGuess:
        FakeLanguageId.calls += 1
        return FakeLanguageId.canned.get(sha256_hex(audio_wav), LanguageGuess("ur", 0.9))


class FakeTts:
    fail_next: list[ProviderError] = []
    calls: list[tuple[str, str]] = []            # (text, language)

    def __init__(self, config: dict | None = None) -> None:
        self.config = config or {}

    @classmethod
    def reset(cls) -> None:
        cls.fail_next, cls.calls = [], []

    def synthesize(self, text: str, *, language: str) -> TtsOutput:
        if os.environ.get("APP_ENV") == "test":
            FakeTts.calls.append((text, language))
        if FakeTts.fail_next:
            raise FakeTts.fail_next.pop(0)
        rate = 16000
        duration_ms = min(10_000, max(300, len(text) * 50))
        freq = 330 if language == "ur" else 220
        frames = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate)))
                          for i in range(rate * duration_ms // 1000))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(frames)
        return TtsOutput(audio_wav=buf.getvalue(), sample_rate_hz=rate, duration_ms=duration_ms)
