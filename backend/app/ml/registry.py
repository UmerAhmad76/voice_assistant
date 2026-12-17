"""Maps a registry row (ai_models.provider + config) to a live provider object. Instances are cached because
real providers hold heavy models. Adding a provider = one entry here + one class; nothing else changes."""
import json
from collections.abc import Callable
from functools import lru_cache

from app.ml.providers.fake import FakeLanguageId, FakeStt, FakeTts
from app.ml.types import LanguageIdProvider, ModelSpec, SttProvider, TtsProvider


def _espeak(config: dict):
    from app.ml.providers.espeak import EspeakTts
    return EspeakTts(config)


def _faster_whisper(config: dict):
    from app.ml.providers.faster_whisper import FasterWhisperStt   # lazy: optional dependency
    return FasterWhisperStt(config)


_FACTORIES: dict[str, dict[str, Callable[[dict], object]]] = {
    "stt": {"fake": FakeStt, "faster_whisper": _faster_whisper},
    "tts": {"fake": FakeTts, "espeak_ng": _espeak},
    "language_id": {"fake": FakeLanguageId, "faster_whisper": _faster_whisper},
}


def known_providers(kind: str) -> set[str]:
    return set(_FACTORIES.get(kind, {}))


@lru_cache(maxsize=64)
def _build(kind: str, provider: str, config_json: str):
    return _FACTORIES[kind][provider](json.loads(config_json))


def _get(spec: ModelSpec):
    factories = _FACTORIES.get(spec.kind, {})
    if spec.provider not in factories:
        raise LookupError(f"no '{spec.provider}' provider for kind '{spec.kind}'")
    return _build(spec.kind, spec.provider, json.dumps(spec.config, sort_keys=True))


def stt_for(spec: ModelSpec) -> SttProvider:
    return _get(spec)          # type: ignore[return-value]


def tts_for(spec: ModelSpec) -> TtsProvider:
    return _get(spec)          # type: ignore[return-value]


def language_id_for(spec: ModelSpec) -> LanguageIdProvider:
    return _get(spec)          # type: ignore[return-value]
