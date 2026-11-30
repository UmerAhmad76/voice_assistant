"""Allowed values for constrained columns. DB CHECKs are generated from these."""
from enum import StrEnum


class UserRole(StrEnum):
    ADMIN = "admin"
    OPERATOR = "operator"
    RATER = "rater"          # people who give MOS scores
    END_USER = "end_user"    # patient / customer


class UserStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class ModelKind(StrEnum):
    STT = "stt"
    TTS = "tts"
    LANGUAGE_ID = "language_id"
    LLM = "llm"


class ModelStatus(StrEnum):
    ACTIVE = "active"
    DEPRECATED = "deprecated"


class RouteKind(StrEnum):
    STT = "stt"
    TTS = "tts"


class TextDirection(StrEnum):
    LTR = "ltr"
    RTL = "rtl"


class Domain(StrEnum):
    HEALTHCARE = "healthcare"
    CUSTOMER_SUPPORT = "customer_support"


class ConversationStatus(StrEnum):
    ACTIVE = "active"
    COMPLETED = "completed"
    ABANDONED = "abandoned"


class Speaker(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class Script(StrEnum):
    ARABIC = "arabic"   # Urdu in Nastaliq/Arabic script
    LATIN = "latin"     # English, or Roman Urdu


class ClarificationReason(StrEnum):
    LOW_STT_CONFIDENCE = "low_stt_confidence"
    LOW_LANGUAGE_CONFIDENCE = "low_language_confidence"
    AMBIGUOUS_INTENT = "ambiguous_intent"


class ClarificationStatus(StrEnum):
    PENDING = "pending"        # question asked, waiting for the user
    RESOLVED = "resolved"      # user answered, we proceeded
    ABANDONED = "abandoned"    # user left / timed out


class LanguageProfile(StrEnum):
    """Language mix of an evaluation sample. 'mixed' = code-switched Urdu/English."""
    UR = "ur"
    EN = "en"
    MIXED = "mixed"


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class MosDimension(StrEnum):
    NATURALNESS = "naturalness"
    INTELLIGIBILITY = "intelligibility"
    PRONUNCIATION = "pronunciation"   # important for Urdu names/terms


class JobKind(StrEnum):
    PROCESS_AUDIO_TURN = "process_audio_turn"
    EVAL_RUN = "eval_run"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
