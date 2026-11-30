"""SQL for MOS (Mean Opinion Score) ratings of TTS outputs."""
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import AIModel, MosRating, Turn, TtsOutput


def get_tts_output(db: Session, tts_output_id: UUID) -> TtsOutput | None:
    return db.get(TtsOutput, tts_output_id)


def upsert_rating(db: Session, *, tts_output_id: UUID, rater_id: UUID, dimension: str, score: int,
                  comment: str | None) -> MosRating:
    """Set-to-value semantics: re-submitting overwrites the rater's own earlier score (idempotent)."""
    stmt = (insert(MosRating).values(tts_output_id=tts_output_id, rater_id=rater_id, dimension=dimension,
                                     score=score, comment=comment)
            .on_conflict_do_update(index_elements=["tts_output_id", "rater_id", "dimension"],
                                   set_={"score": score, "comment": comment})
            .returning(MosRating))
    return db.scalars(stmt).one()


def unrated_tasks(db: Session, *, rater_id: UUID, dimension: str, after: UUID | None, limit: int):
    rated = select(MosRating.id).where(MosRating.tts_output_id == TtsOutput.id, MosRating.rater_id == rater_id,
                                       MosRating.dimension == dimension).exists()
    stmt = (select(TtsOutput.id, TtsOutput.language_code, Turn.text)
            .join(Turn, Turn.id == TtsOutput.turn_id).where(~rated))
    if after:
        stmt = stmt.where(TtsOutput.id > after)
    return db.execute(stmt.order_by(TtsOutput.id).limit(limit + 1)).all()


def summary(db: Session, *, model_id: UUID | None, language: str | None):
    stmt = (select(TtsOutput.model_id, AIModel.name, TtsOutput.language_code, MosRating.dimension,
                   func.count(), func.avg(MosRating.score))
            .join(TtsOutput, TtsOutput.id == MosRating.tts_output_id).join(AIModel, AIModel.id == TtsOutput.model_id))
    if model_id:
        stmt = stmt.where(TtsOutput.model_id == model_id)
    if language:
        stmt = stmt.where(TtsOutput.language_code == language)
    stmt = stmt.group_by(TtsOutput.model_id, AIModel.name, TtsOutput.language_code, MosRating.dimension)
    return db.execute(stmt.order_by(AIModel.name, TtsOutput.language_code, MosRating.dimension).limit(500)).all()
