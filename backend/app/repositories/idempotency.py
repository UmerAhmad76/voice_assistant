"""SQL for idempotency keys."""
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import IdempotencyKey


def delete_expired(db: Session, user_id: UUID, key: str) -> None:
    """Lets a key be reused after its retention window (24h) without a cleanup job being required."""
    db.execute(delete(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key,
                                            IdempotencyKey.expires_at <= func.now()))


def try_insert(db: Session, *, user_id: UUID, key: str, request_hash: str, ttl_hours: int) -> bool:
    """Claim the key. If another transaction is mid-flight with the same key, this statement WAITS for it to
    finish (unique-index behaviour), which is exactly what serializes concurrent duplicates.
    Returns True if we own the key, False if a committed row already exists."""
    expires_at = datetime.now(timezone.utc) + timedelta(hours=ttl_hours)
    stmt = (insert(IdempotencyKey).values(user_id=user_id, key=key, request_hash=request_hash, expires_at=expires_at)
            .on_conflict_do_nothing(index_elements=["user_id", "key"]).returning(IdempotencyKey.key))
    return db.scalar(stmt) is not None


def get(db: Session, user_id: UUID, key: str) -> IdempotencyKey | None:
    return db.scalar(select(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key))


def store_response(db: Session, *, user_id: UUID, key: str, status: int, body: Any) -> None:
    db.execute(update(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key)
               .values(response_status=status, response_body=body))
