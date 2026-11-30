"""Import every model so Base.metadata (and Alembic) can see all tables."""
from app.db.models.auth import RefreshToken
from app.db.models.clarification import Clarification
from app.db.models.conversation import AudioAsset, Conversation, Turn
from app.db.models.evaluation import EvalDataset, EvalResult, EvalRun, EvalSample, MosRating
from app.db.models.idempotency import IdempotencyKey
from app.db.models.identity import User
from app.db.models.jobs import Job
from app.db.models.reference import AIModel, Language, LanguageModelRoute
from app.db.models.speech import LanguageSegment, SttResult, TtsOutput

__all__ = [
    "AIModel", "AudioAsset", "Clarification", "Conversation", "EvalDataset", "EvalResult", "EvalRun",
    "EvalSample", "IdempotencyKey", "Job", "Language", "LanguageModelRoute", "LanguageSegment", "MosRating", "RefreshToken", "SttResult",
    "Turn", "TtsOutput", "User",
]
