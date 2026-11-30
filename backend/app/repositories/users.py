"""All SQL for users lives here (routers/services never write queries)."""
from datetime import timedelta
from uuid import UUID

from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session

from app.db.models import User


def get_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email))


def get_by_id(db: Session, user_id: UUID) -> User | None:
    return db.get(User, user_id)


def add(db: Session, *, email: str, password_hash: str, display_name: str, role: str) -> User:
    user = User(email=email, password_hash=password_hash, display_name=display_name, role=role)
    db.add(user)
    db.flush()  # surfaces a unique-email violation now, inside the caller's try/except
    return user


def register_failed_login(db: Session, user_id: UUID, *, max_failures: int, lock_minutes: int) -> None:
    """One atomic UPDATE (no read-modify-write), so parallel guesses cannot slip past the counter."""
    db.execute(
        update(User).where(User.id == user_id).values(
            failed_login_count=User.failed_login_count + 1,
            locked_until=case(
                (User.failed_login_count + 1 >= max_failures, func.now() + timedelta(minutes=lock_minutes)),
                else_=User.locked_until,
            ),
        )
    )


def reset_login_state(db: Session, user_id: UUID) -> None:
    db.execute(update(User).where(User.id == user_id).values(failed_login_count=0, locked_until=None))
