"""Idempotency keys: remember the response of a mutation so a retried request cannot run it twice."""
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, SmallInteger, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class IdempotencyKey(Base):
    """Scoped per user: the same key from two users never collides. Written in the SAME transaction as the
    business change, so 'key recorded' and 'work done' can never disagree."""
    __tablename__ = "idempotency_keys"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)  # same key + different request => conflict
    # Both NULL only while the owning transaction is still running (never visible once committed).
    response_status: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    response_body: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)  # cleanup job

    __table_args__ = (
        CheckConstraint("char_length(key) BETWEEN 8 AND 128", name="key_length"),
        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_hex"),
        CheckConstraint("(response_status IS NULL) = (response_body IS NULL)", name="response_complete"),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
    )
