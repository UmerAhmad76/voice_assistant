"""MOS rating workflow. PRIVACY NOTE: raters hear assistant speech generated for real conversations. They are shown
the audio, language and spoken text only (never the user or conversation ids), but in a real healthcare deployment
you must anonymise/consent or rate synthetic prompts instead."""
import logging
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.db.enums import MosDimension
from app.db.models import User
from app.repositories import audio as audio_repo
from app.repositories import mos as repo
from app.schemas.mos import MosSummaryRow, MosTask, MosTaskPage
from app.storage.base import AudioStorage, key_from_uri

logger = logging.getLogger("app.mos")


def rate(db: Session, *, rater: User, tts_output_id: UUID, dimension: MosDimension, score: int, comment: str | None):
    if repo.get_tts_output(db, tts_output_id) is None:
        raise NotFoundError("TTS output not found")
    row = repo.upsert_rating(db, tts_output_id=tts_output_id, rater_id=rater.id, dimension=dimension.value,
                             score=score, comment=comment)
    db.commit()
    logger.info("mos.rated", extra={"fields": {"rater_id": str(rater.id), "tts_output_id": str(tts_output_id),
                                               "dimension": dimension.value, "score": score}})
    return row


def tasks(db: Session, *, rater: User, dimension: MosDimension, after: UUID | None, limit: int) -> MosTaskPage:
    rows = repo.unrated_tasks(db, rater_id=rater.id, dimension=dimension.value, after=after, limit=limit)
    page = rows[:limit]
    return MosTaskPage(dimension=dimension, items=[MosTask(tts_output_id=i, language_code=l, text=t) for i, l, t in page],
                       next_after=page[-1][0] if len(rows) > limit else None)


def audio_bytes(db: Session, storage: AudioStorage, tts_output_id: UUID) -> bytes:
    out = repo.get_tts_output(db, tts_output_id)
    asset = audio_repo.get(db, out.audio_asset_id) if out else None
    if asset is None:
        raise NotFoundError("TTS output not found")
    return storage.get(key_from_uri(asset.storage_uri))


def summary(db: Session, *, model_id: UUID | None, language: str | None) -> list[MosSummaryRow]:
    return [MosSummaryRow(model_id=m, model_name=n, language_code=l, dimension=d, ratings=c, mean_score=round(float(a), 3))
            for m, n, l, d, c, a in repo.summary(db, model_id=model_id, language=language)]
