"""WAV validation. We accept PCM WAV only: the stdlib can verify it fully (rate, duration, truncation) with no
native decoder, which keeps the attack surface small. The frontend records/converts to 16 kHz mono WAV."""
import io
import wave
from dataclasses import dataclass

from app.core.errors import BadRequestError


@dataclass(frozen=True)
class WavInfo:
    sample_rate_hz: int
    channels: int
    sample_width: int
    duration_ms: int


def _bad(message: str, code: str = "INVALID_AUDIO") -> BadRequestError:
    return BadRequestError(message, code=code)


def inspect_wav(data: bytes, *, max_seconds: int, min_rate: int, max_rate: int) -> WavInfo:
    """Never trusts the filename or Content-Type: validates the bytes themselves."""
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise _bad("Audio must be a PCM WAV file", "UNSUPPORTED_AUDIO_FORMAT")
    try:
        with wave.open(io.BytesIO(data)) as w:   # raises wave.Error for non-PCM / corrupt headers
            rate, channels, width, frames = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
            if not (min_rate <= rate <= max_rate):
                raise _bad(f"Sample rate must be between {min_rate} and {max_rate} Hz")
            if channels not in (1, 2):
                raise _bad("Audio must be mono or stereo")
            if frames == 0:
                raise _bad("Audio is empty")
            duration_ms = int(frames * 1000 / rate)
            if duration_ms > max_seconds * 1000:
                raise _bad(f"Audio is longer than {max_seconds} seconds", "AUDIO_TOO_LONG")
            if len(w.readframes(frames)) != frames * channels * width:   # header promises more than the file holds
                raise _bad("Audio file is truncated or corrupt")
    except (wave.Error, EOFError) as exc:
        raise _bad("Audio file is corrupt or not PCM WAV") from exc
    return WavInfo(rate, channels, width, duration_ms)
