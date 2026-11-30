"""SQL for audio_assets. Content-addressed: the same bytes always map to the same row."""
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import AudioAsset


def get(db: Session, asset_id: UUID) -> AudioAsset | None:
    return db.get(AudioAsset, asset_id)


def get_or_create(db: Session, *, sha256: str, storage_uri: str, mime_type: str, sample_rate_hz: int,
                  duration_ms: int, size_bytes: int) -> AudioAsset:
    db.execute(insert(AudioAsset).values(
        sha256=sha256, storage_uri=storage_uri, mime_type=mime_type, sample_rate_hz=sample_rate_hz,
        duration_ms=duration_ms, size_bytes=size_bytes).on_conflict_do_nothing(index_elements=["sha256"]))
    return db.scalars(select(AudioAsset).where(AudioAsset.sha256 == sha256)).one()
