"""Reference data: languages, AI model registry, and language -> model routing."""
from uuid import UUID

from sqlalchemy import (
    CheckConstraint, ForeignKey, ForeignKeyConstraint, SmallInteger, Text, UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, enum_check
from app.db.enums import ModelKind, ModelStatus, RouteKind, TextDirection


class Language(Base):
    """Languages we support. A table (not enum) so adding e.g. Punjabi = INSERT, not migration."""
    __tablename__ = "languages"

    code: Mapped[str] = mapped_column(Text, primary_key=True)  # BCP-47 style: 'ur', 'en'
    name: Mapped[str] = mapped_column(Text, nullable=False)
    direction: Mapped[str] = mapped_column(Text, nullable=False)  # rtl matters for Urdu UI

    __table_args__ = (
        UniqueConstraint("name"),
        CheckConstraint(enum_check("direction", TextDirection), name="direction_valid"),
    )


class AIModel(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Registry of every STT/TTS/language-id/LLM model + version we can run."""
    __tablename__ = "ai_models"

    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)       # e.g. 'whisper-large-v3'
    version: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)   # 'local', 'openai', ...
    # Genuinely free-form: each provider has different tuning params.
    config: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=ModelStatus.ACTIVE.value)

    __table_args__ = (
        UniqueConstraint("kind", "name", "version"),
        UniqueConstraint("id", "kind"),  # target for the composite FK in language_model_routes
        CheckConstraint(enum_check("kind", ModelKind), name="kind_valid"),
        CheckConstraint(enum_check("status", ModelStatus), name="status_valid"),
    )


class LanguageModelRoute(UUIDPrimaryKeyMixin, Base):
    """Which STT/TTS model serves which language (priority 0 = primary, 1+ = fallback)."""
    __tablename__ = "language_model_routes"

    language_code: Mapped[str] = mapped_column(ForeignKey("languages.code", ondelete="RESTRICT"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")

    __table_args__ = (
        # Composite FK: DB guarantees an 'stt' route can never point at a 'tts' model.
        ForeignKeyConstraint(["model_id", "kind"], ["ai_models.id", "ai_models.kind"], ondelete="RESTRICT"),
        UniqueConstraint("language_code", "kind", "priority"),
        CheckConstraint(enum_check("kind", RouteKind), name="kind_valid"),
        CheckConstraint("priority >= 0", name="priority_non_negative"),
    )
