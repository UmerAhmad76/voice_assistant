"""Provider-agnostic types and interfaces. The pipeline depends ONLY on these, so swapping Whisper for a cloud
API (or a fake in tests) never touches pipeline code."""
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID


class ProviderError(Exception):
    """Base for provider failures. `transient` decides retry-vs-fail; `code` is the stable value stored/logged."""
    transient = True
    code = "PROVIDER_ERROR"


class ProviderTimeout(ProviderError):
    code = "PROVIDER_TIMEOUT"


class ProviderUnavailable(ProviderError):
    code = "PROVIDER_UNAVAILABLE"


class ProviderRejected(ProviderError):
    """The provider refused THIS input (e.g. unintelligible audio). Retrying will not help."""
    transient = False
    code = "PROVIDER_REJECTED"


class ProviderNotConfigured(ProviderError):
    """The registry points at a provider that does not exist / cannot load. An operator must fix it."""
    transient = False
    code = "PROVIDER_NOT_CONFIGURED"


@dataclass(frozen=True)
class ModelSpec:
    """A registry row detached from the ORM, safe to carry across transactions."""
    id: UUID
    kind: str
    name: str
    version: str
    provider: str
    config: dict = field(default_factory=dict)


@dataclass(frozen=True)
class SttSegment:
    text: str
    language: str       # 'ur' / 'en' ...
    script: str         # 'arabic' | 'latin'
    start_ms: int
    end_ms: int
    confidence: float


@dataclass(frozen=True)
class SttOutput:
    transcript: str
    segments: list[SttSegment]
    detected_language: str
    language_confidence: float
    stt_confidence: float


@dataclass(frozen=True)
class TtsOutput:
    audio_wav: bytes
    sample_rate_hz: int
    duration_ms: int


@dataclass(frozen=True)
class LanguageGuess:
    language: str
    confidence: float


@dataclass(frozen=True)
class ReplyOutput:
    text: str
    language: str
    intent: str
    intent_confidence: float   # below the configured threshold => ask the user to clarify instead of answering


class SttProvider(Protocol):
    def transcribe(self, audio_wav: bytes, *, language_hint: str | None) -> SttOutput: ...


class TtsProvider(Protocol):
    def synthesize(self, text: str, *, language: str) -> TtsOutput: ...


class LanguageIdProvider(Protocol):
    def detect(self, audio_wav: bytes) -> LanguageGuess: ...


class ReplyGenerator(Protocol):
    def reply(self, *, domain: str, language: str, user_text: str, history: list[tuple[str, str]]) -> ReplyOutput: ...
