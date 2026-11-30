"""Identity: who can use the system (end users, operators, raters, admins)."""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, enum_check
from app.db.enums import UserRole, UserStatus


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)  # never plaintext
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False, server_default=UserRole.END_USER.value)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=UserStatus.ACTIVE.value)
    # Brute-force protection (per account, shared across all app instances via the DB).
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # NULL = not locked

    __table_args__ = (
        UniqueConstraint("email"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint(enum_check("role", UserRole), name="role_valid"),
        CheckConstraint(enum_check("status", UserStatus), name="status_valid"),
        CheckConstraint("failed_login_count >= 0", name="failed_logins_non_negative"),
    )
