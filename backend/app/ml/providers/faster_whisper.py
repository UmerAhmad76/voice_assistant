"""Local multilingual STT using CTranslate2 Whisper. Code-switch segments are script-based estimates."""
import io
import math
import wave

from app.ml.code_switch import segment_by_script
from app.ml.types import LanguageGuess, ProviderRejected, ProviderUnavailable, SttOutput

def pcm_to_float(audio_wav: bytes):
    """Decode validated PCM WAV to mono 16 kHz float32 without a native container decoder."""
    import numpy as np
    from scipy.signal import resample_poly

    with wave.open(io.BytesIO(audio_wav)) as w:
        rate, channels, width, frames = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(frames)
    if width == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128
    elif width == 2:
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
    elif width == 3:
        triplets = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = triplets[:, 0] | (triplets[:, 1] << 8) | (triplets[:, 2] << 16)
        samples = ((values ^ 0x800000) - 0x800000).astype(np.float32) / 8388608
    elif width == 4:
        samples = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648
    else:
        raise ProviderRejected("Unsupported PCM sample width")
    samples = samples.reshape(-1, channels).mean(axis=1)
    if rate != 16000:
        divisor = math.gcd(rate, 16000)
        samples = resample_poly(samples, 16000 // divisor, rate // divisor)
    if not samples.size or float(np.sqrt(np.mean(samples ** 2))) < 0.0001:
        raise ProviderRejected("No speech detected (silent audio)")
    return np.ascontiguousarray(samples, dtype=np.float32), int(frames * 1000 / rate)


class FasterWhisperStt:

    def __init__(self, config: dict | None = None) -> None:
        self.config = config or {}
        self._model = None
        from threading import Lock
        self._lock = Lock()

    def _load(self):
        with self._lock:
            return self._load_locked()

    def _load_locked(self):
        if self._model is None:
            try:
                from faster_whisper import WhisperModel  # imported lazily: optional dependency
            except ImportError as exc:
                raise ProviderUnavailable("faster-whisper is not installed") from exc
            self._model = WhisperModel(
                self.config.get("model_size", "small"), device=self.config.get("device", "cpu"),
                compute_type=self.config.get("compute_type", "int8"))
        return self._model

    def transcribe(self, audio_wav: bytes, *, language_hint: str | None) -> SttOutput:
        audio, duration_ms = pcm_to_float(audio_wav)
        model = self._load()
        segments, info = model.transcribe(audio, language=language_hint, beam_size=5,
                                          vad_filter=True, condition_on_previous_text=False)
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


    def detect(self, audio_wav: bytes) -> LanguageGuess:
        # Whisper estimates one clip-level language, not token-level code switching.
        output = self.transcribe(audio_wav, language_hint=None)
        return LanguageGuess(output.detected_language, output.language_confidence)
