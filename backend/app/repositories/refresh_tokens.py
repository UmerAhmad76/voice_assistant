"""SQL for refresh tokens. `consume` is a single atomic UPDATE so a token can be used exactly once."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models import RefreshToken


def add(db: Session, *, user_id: UUID, family_id: UUID, token_hash: str, session_started_at: datetime,
        expires_at: datetime, user_agent: str | None, ip_address: str | None) -> RefreshToken:
    row = RefreshToken(user_id=user_id, family_id=family_id, token_hash=token_hash,
                       session_started_at=session_started_at, expires_at=expires_at,
                       user_agent=user_agent, ip_address=ip_address)
    db.add(row)
    db.flush()
    return row


def consume(db: Session, token_hash: str) -> RefreshToken | None:
    """Mark a currently-valid token as used and return it; None if unknown, used, revoked or expired.
    Atomic: two concurrent requests with the same token cannot both succeed."""
    return db.scalar(
        update(RefreshToken)
        .where(RefreshToken.token_hash == token_hash, RefreshToken.used_at.is_(None),
               RefreshToken.revoked_at.is_(None), RefreshToken.expires_at > func.now())
        .values(used_at=func.now())
        .returning(RefreshToken)
        .execution_options(synchronize_session=False)
    )


def get_by_hash(db: Session, token_hash: str) -> RefreshToken | None:
    return db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))


def revoke_family(db: Session, family_id: UUID) -> None:
    db.execute(update(RefreshToken).where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
               .values(revoked_at=func.now()))


def revoke_all_for_user(db: Session, user_id: UUID) -> None:
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
               .values(revoked_at=func.now()))
