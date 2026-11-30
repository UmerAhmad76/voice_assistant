"""Voice turns: upload audio (202 + job), poll the job, download a turn's audio."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile, status
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from app.api.deps import DbSession, get_audio_storage
from app.api.responses import idempotent_response, read_capped
from app.api.v1.conversations import ConversationUser, IdempotencyKey
from app.core.config import get_settings
from app.schemas.jobs import JobOut
from app.services import audio_service, conversation_service
from app.storage.base import AudioStorage

router = APIRouter(prefix="/conversations", tags=["voice"])
LanguageHint = Annotated[str | None, Form(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")]


@router.post("/{conversation_id}/audio-turns", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def submit_audio_turn(
    conversation_id: UUID, request: Request, db: DbSession, user: ConversationUser, idempotency_key: IdempotencyKey,
    storage: Annotated[AudioStorage, Depends(get_audio_storage)], audio: Annotated[UploadFile, File()],
    language_hint: LanguageHint = None,
):
    """Upload a PCM WAV. Returns 202 with a job; poll GET /jobs/{id}, then read the new turns."""
    settings = get_settings()
    request.app.state.upload_limiter.check(str(user.id))                        # per-user throttle
    await run_in_threadpool(audio_service.precheck, db, user=user, conversation_id=conversation_id,
                            language_hint=language_hint, settings=settings)     # authz BEFORE reading the body
    data = await read_capped(audio, settings.audio_max_bytes)
    result = await run_in_threadpool(
        audio_service.submit_audio_turn, db, user=user, conversation_id=conversation_id, idem_key=idempotency_key,
        audio=data, language_hint=language_hint, storage=storage, settings=settings)
    return idempotent_response(result)


@router.get("/{conversation_id}/turns/{turn_id}/audio", response_class=Response)
def get_turn_audio(conversation_id: UUID, turn_id: UUID, db: DbSession, user: ConversationUser,
                   storage=Depends(get_audio_storage)) -> Response:
    data = conversation_service.get_turn_audio(db, user=user, conversation_id=conversation_id, turn_id=turn_id,
                                               storage=storage)
    return Response(content=data, media_type="audio/wav", headers={
        "Cache-Control": "private, no-store", "Content-Disposition": 'inline; filename="turn.wav"'})
