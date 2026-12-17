"""Conversation core: audio files, conversations (sessions) and their turns."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Text,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin, enum_check
from app.db.enums import ConversationStatus, Domain, Speaker


class AudioAsset(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Metadata of a stored audio file (bytes live on disk/S3, not in Postgres)."""
    __tablename__ = "audio_assets"

    storage_uri: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    sample_rate_hz: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)  # dedupe + integrity

    __table_args__ = (
        UniqueConstraint("storage_uri"),
        UniqueConstraint("sha256"),
        CheckConstraint("sample_rate_hz > 0", name="sample_rate_positive"),
        CheckConstraint("duration_ms >= 0", name="duration_non_negative"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_hex"),
    )


class Conversation(UUIDPrimaryKeyMixin, Base):
    """One voice session between a user and the assistant in a given domain."""
    __tablename__ = "conversations"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    domain: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=ConversationStatus.ACTIVE.value)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # NULL has one clear meaning here: the conversation has not ended yet.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(enum_check("domain", Domain), name="domain_valid"),
        CheckConstraint(enum_check("status", ConversationStatus), name="status_valid"),
        # Lifecycle invariant: ended_at is set if and only if the conversation is not active.
        CheckConstraint("(status = 'active') = (ended_at IS NULL)", name="ended_iff_not_active"),
        CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="ended_after_started"),
        # Keyset-pagination indexes: (owner, started_at, id) for "my conversations", (started_at, id) for staff.
        Index("ix_conversations_user_id_started_at_id", "user_id", "started_at", "id"),
        Index("ix_conversations_started_at_id", "started_at", "id"),
    )


class Turn(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One utterance (user speech or assistant reply) inside a conversation."""
    __tablename__ = "turns"

    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)  # order inside conversation, starts at 1
    speaker: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)    # final text (selected transcript / reply)
    # NULL = text-only turn (no audio exists), a distinct and legal state.
    audio_asset_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("audio_assets.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    language_code: Mapped[str] = mapped_column(ForeignKey("languages.code", ondelete="RESTRICT"), nullable=False, index=True)
    is_code_switched: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")

    @property
    def has_audio(self) -> bool:
        return self.audio_asset_id is not None

    __table_args__ = (
        # Also serves as the index for conversation_id lookups (leftmost column).
        UniqueConstraint("conversation_id", "seq"),
        # Lets child tables (clarifications) prove a turn belongs to a specific conversation.
        UniqueConstraint("id", "conversation_id"),
        CheckConstraint("seq >= 1", name="seq_positive"),
        CheckConstraint(enum_check("speaker", Speaker), name="speaker_valid"),
    )
