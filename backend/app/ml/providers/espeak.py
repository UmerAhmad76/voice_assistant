"""Optional offline speech synthesis via the eSpeak NG executable.

The executable is configured by the process operator, not model registry data.
Text is passed on stdin, never interpolated into a command or shell.
"""
import os
import subprocess
import tempfile
from pathlib import Path

from app.audio.wav import inspect_wav
from app.core.errors import BadRequestError
from app.ml.types import ProviderNotConfigured, ProviderRejected, ProviderTimeout, ProviderUnavailable, TtsOutput


class EspeakTts:
    def __init__(self, config=None):
        self.config = config or {}

    def synthesize(self, text: str, *, language: str) -> TtsOutput:
        if language not in {"en", "ur"}:
            raise ProviderRejected("Unsupported speech language")
        speed = self.config.get("speed", 155)
        if type(speed) is not int or not 80 <= speed <= 300:
            raise ProviderNotConfigured("eSpeak speed must be an integer from 80 to 300")
        try:
            with tempfile.TemporaryDirectory(prefix="sada-tts-") as directory:
                output = Path(directory) / "reply.wav"
                subprocess.run(
                    [os.getenv("ESPEAK_NG_PATH", "espeak-ng"), "-v", language, "-s", str(speed),
                     "-b", "1", "-w", str(output), "--stdin"],
                    input=text.encode("utf-8"), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    check=True, timeout=25,
                )
                data = output.read_bytes()
        except FileNotFoundError as exc:
            raise ProviderNotConfigured("eSpeak NG executable or output is unavailable") from exc
        except subprocess.TimeoutExpired as exc:
            raise ProviderTimeout("eSpeak timed out") from exc
        except subprocess.CalledProcessError as exc:
            raise ProviderUnavailable("eSpeak could not synthesize this voice") from exc
        try:
            info = inspect_wav(data, max_seconds=120, min_rate=8000, max_rate=48000)
        except BadRequestError as exc:
            raise ProviderUnavailable("eSpeak produced invalid WAV") from exc
        return TtsOutput(data, info.sample_rate_hz, info.duration_ms)
