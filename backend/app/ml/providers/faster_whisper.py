"""Optional LOCAL STT using faster-whisper (CTranslate2). Install: pip install -r requirements-ml.txt
NOT exercised by the automated tests: it needs a model download and a CPU/GPU. Treat as a reference adapter and
verify it on your machine (see README). Whisper detects ONE language per clip, so code-switch segments come from
the script heuristic in app.ml.code_switch, not from the model."""
import io
import math
import wave

from app.ml.code_switch import segment_by_script
from app.ml.types import ProviderRejected, ProviderUnavailable, SttOutput


class FasterWhisperStt:
    _model = None   # loaded lazily, once per process (loading takes seconds and ~1 GB)

    def __init__(self, config: dict | None = None) -> None:
        self.config = config or {}

    def _load(self):
        if FasterWhisperStt._model is None:
            try:
                from faster_whisper import WhisperModel  # imported lazily: optional dependency
            except ImportError as exc:
                raise ProviderUnavailable("faster-whisper is not installed") from exc
            FasterWhisperStt._model = WhisperModel(
                self.config.get("model_size", "small"), device=self.config.get("device", "cpu"),
                compute_type=self.config.get("compute_type", "int8"))
        return FasterWhisperStt._model

    def transcribe(self, audio_wav: bytes, *, language_hint: str | None) -> SttOutput:
        model = self._load()
        with wave.open(io.BytesIO(audio_wav)) as w:
            duration_ms = int(w.getnframes() * 1000 / w.getframerate())
        segments, info = model.transcribe(io.BytesIO(audio_wav), language=language_hint, beam_size=5)
        parts = list(segments)                     # the generator runs the decoding here
        transcript = " ".join(p.text.strip() for p in parts).strip()
        if not transcript:
            raise ProviderRejected("no speech detected")
        confidence = sum(math.exp(p.avg_logprob) for p in parts) / len(parts)   # mean per-segment probability
        confidence = max(0.0, min(1.0, confidence))
        return SttOutput(
            transcript=transcript,
            segments=segment_by_script(transcript, total_ms=duration_ms, confidence=confidence),
            detected_language=info.language, language_confidence=float(info.language_probability),
            stt_confidence=confidence)
