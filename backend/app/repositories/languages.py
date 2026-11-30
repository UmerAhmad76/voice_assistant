"""SQL for the languages reference table (tiny, fixed-size list)."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Language


def exists(db: Session, code: str) -> bool:
    return db.scalar(select(Language.code).where(Language.code == code)) is not None


def list_all(db: Session) -> list[Language]:
    # Bounded by design: a handful of supported languages, so no pagination.
    return list(db.scalars(select(Language).order_by(Language.code)))
