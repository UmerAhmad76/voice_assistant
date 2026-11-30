"""MOS (Mean Opinion Score) rating of synthesized speech. Raters rate; operators/admins read the summary."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.api.deps import DbSession, RaterOrStaff, RaterUser, StaffUser, get_audio_storage
from app.db.enums import MosDimension
from app.schemas.mos import MosSummaryRow, MosTaskPage, RatingOut, RatingSet
from app.services import mos_service as service

router = APIRouter(prefix="/mos", tags=["mos"])


@router.get("/tasks", response_model=MosTaskPage)
def tasks(db: DbSession, rater: RaterUser, dimension: MosDimension, after: UUID | None = None,
          limit: Annotated[int, Query(ge=1, le=50)] = 20) -> MosTaskPage:
    """TTS outputs this rater has not yet scored on `dimension`."""
    return service.tasks(db, rater=rater, dimension=dimension, after=after, limit=limit)


@router.put("/tts-outputs/{tts_output_id}/ratings/{dimension}", response_model=RatingOut)
def rate(tts_output_id: UUID, dimension: MosDimension, body: RatingSet, db: DbSession, rater: RaterUser) -> RatingOut:
    """Set (or change) YOUR score for one dimension. Idempotent."""
    row = service.rate(db, rater=rater, tts_output_id=tts_output_id, dimension=dimension, score=body.score,
                       comment=body.comment)
    return RatingOut.model_validate(row)


@router.get("/tts-outputs/{tts_output_id}/audio", response_class=Response)
def audio(tts_output_id: UUID, db: DbSession, _user: RaterOrStaff, storage=Depends(get_audio_storage)) -> Response:
    return Response(content=service.audio_bytes(db, storage, tts_output_id), media_type="audio/wav",
                    headers={"Cache-Control": "private, no-store"})


@router.get("/summary", response_model=list[MosSummaryRow])
def summary(db: DbSession, _user: StaffUser, model_id: UUID | None = None,
            language: Annotated[str | None, Query(max_length=10)] = None) -> list[MosSummaryRow]:
    """Mean score and rating count per TTS model x language x dimension."""
    return service.summary(db, model_id=model_id, language=language)
