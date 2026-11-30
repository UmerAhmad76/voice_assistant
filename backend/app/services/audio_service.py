"""Accepting an audio turn: validate the bytes, store them (content-addressed), enqueue ONE background job.
The HTTP call returns 202 immediately; transcription/reply/TTS happen in the worker (third-party calls never
block a request and never run inside a database transaction)."""
import hashlib
import logging
from uuid import UUID

from sqlalchemy.orm import Session

from app.audio.wav import inspect_wav
from app.core.config import Settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError, RateLimitedError
from app.db.enums import ConversationStatus
from app.db.models import User
from app.repositories import audio as audio_repo
from app.repositories import conversations as conv_repo
from app.repositories import jobs as jobs_repo
from app.repositories import languages as languages_repo
from app.schemas.jobs import JobOut
from app.services import idempotency
from app.storage.base import AudioStorage, audio_key

logger = logging.getLogger("app.audio")


def precheck(db: Session, *, user: User, conversation_id: UUID, language_hint: str | None, settings: Settings) -> None:
    """Cheap authorization/state checks done BEFORE the upload body is read, so a stranger (or a flooder)
    cannot make us read, validate or store anything."""
    conv = conv_repo.get(db, conversation_id, owner_id=user.id)
    if conv is None:
        raise NotFoundError("Conversation not found")
    if conv.status != ConversationStatus.ACTIVE.value:
        raise ConflictError("Conversation has ended", code="CONVERSATION_NOT_ACTIVE")
    if language_hint is not None and not languages_repo.exists(db, language_hint):
        raise BadRequestError("Unsupported language", code="UNKNOWN_LANGUAGE", details={"language_hint": language_hint})
    if jobs_repo.count_open_for_user(db, user.id) >= settings.max_pending_jobs_per_user:
        raise RateLimitedError("Too many audio turns are still being processed", code="TOO_MANY_PENDING_JOBS")


def submit_audio_turn(db: Session, *, user: User, conversation_id: UUID, idem_key: str, audio: bytes,
                      language_hint: str | None, storage: AudioStorage, settings: Settings) -> idempotency.IdempotentResult:
    info = inspect_wav(audio, max_seconds=settings.audio_max_seconds, min_rate=settings.audio_min_sample_rate,
                       max_rate=settings.audio_max_sample_rate)
    sha = hashlib.sha256(audio).hexdigest()
    # Content-addressed + idempotent write, done OUTSIDE the DB transaction. A crash after this line only leaves a
    # file the cleanup job will collect; it can never leave a row pointing at a missing file.
    uri = storage.put(audio_key(sha), audio)
    fingerprint = idempotency.request_hash(f"audio_turns.submit:{conversation_id}",
                                           {"sha256": sha, "language_hint": language_hint})

    def handler():
        conv = conv_repo.get(db, conversation_id, owner_id=user.id)   # re-check: it may have ended meanwhile
        if conv is None:
            raise NotFoundError("Conversation not found")
        if conv.status != ConversationStatus.ACTIVE.value:
            raise ConflictError("Conversation has ended", code="CONVERSATION_NOT_ACTIVE")
        asset = audio_repo.get_or_create(db, sha256=sha, storage_uri=uri, mime_type="audio/wav",
                                         sample_rate_hz=info.sample_rate_hz, duration_ms=info.duration_ms,
                                         size_bytes=len(audio))
        job = jobs_repo.add_audio_turn(db, user_id=user.id, conversation_id=conversation_id, audio_asset_id=asset.id,
                                       language_hint=language_hint, max_attempts=settings.job_max_attempts)
        logger.info("audio_turn.queued", extra={"fields": {"user_id": str(user.id), "conversation_id": str(conversation_id),
                                                           "job_id": str(job.id), "duration_ms": info.duration_ms,
                                                           "size_bytes": len(audio)}})
        return 202, JobOut.model_validate(job).model_dump(mode="json")

    return idempotency.execute_once(db, user_id=user.id, key=idem_key, fingerprint=fingerprint, handler=handler)
