"""All SQL for conversations and their turns. `owner_id` is the data-layer ownership scope:
pass a user id to restrict rows to that owner, or None for an explicit, audited staff read."""
from uuid import UUID

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.orm import Session

from app.core.pagination import Cursor
from app.db.enums import ClarificationStatus
from app.db.models import Clarification, Conversation, Turn


def add(db: Session, *, user_id: UUID, domain: str) -> Conversation:
    conv = Conversation(user_id=user_id, domain=domain)
    db.add(conv)
    db.flush()
    db.refresh(conv)  # load server-generated columns (started_at, status, updated_at)
    return conv


def get(db: Session, conversation_id: UUID, *, owner_id: UUID | None, for_update: bool = False) -> Conversation | None:
    stmt = select(Conversation).where(Conversation.id == conversation_id)
    if owner_id is not None:
        stmt = stmt.where(Conversation.user_id == owner_id)   # the ownership filter lives in the query itself
    if for_update:
        stmt = stmt.with_for_update()  # serializes writers of ONE conversation (turn numbering)
    return db.scalar(stmt)


def list_page(db: Session, *, owner_id: UUID | None, status: str | None, domain: str | None,
              cursor: Cursor | None, limit: int) -> list[Conversation]:
    """Keyset pagination, newest first. Fetches limit+1 rows so the caller knows whether a next page exists."""
    stmt = select(Conversation)
    if owner_id is not None:
        stmt = stmt.where(Conversation.user_id == owner_id)
    if status is not None:
        stmt = stmt.where(Conversation.status == status)
    if domain is not None:
        stmt = stmt.where(Conversation.domain == domain)
    if cursor is not None:
        stmt = stmt.where(tuple_(Conversation.started_at, Conversation.id) < tuple_(cursor.ts, cursor.id))
    stmt = stmt.order_by(Conversation.started_at.desc(), Conversation.id.desc()).limit(limit + 1)
    return list(db.scalars(stmt))


def end_active(db: Session, *, conversation_id: UUID, owner_id: UUID, outcome: str) -> Conversation | None:
    """Atomic 'active -> ended' transition. Returns None if it was not active (or not the owner's)."""
    return db.scalar(
        update(Conversation)
        .where(Conversation.id == conversation_id, Conversation.user_id == owner_id, Conversation.status == "active")
        .values(status=outcome, ended_at=func.now())
        .returning(Conversation)
        .execution_options(synchronize_session=False)
    )


def touch(db: Session, conversation_id: UUID) -> None:
    db.execute(update(Conversation).where(Conversation.id == conversation_id).values(updated_at=func.now()))


def abandon_pending_clarifications(db: Session, conversation_id: UUID) -> None:
    """A conversation that ends cannot leave an unanswered question behind."""
    db.execute(update(Clarification)
               .where(Clarification.conversation_id == conversation_id,
                      Clarification.status == ClarificationStatus.PENDING.value)
               .values(status=ClarificationStatus.ABANDONED.value, closed_at=func.now()))


def next_seq(db: Session, conversation_id: UUID) -> int:
    """Caller MUST hold the conversation row lock (get(..., for_update=True)); the unique
    (conversation_id, seq) constraint is the backstop if it does not."""
    return db.scalar(select(func.coalesce(func.max(Turn.seq), 0) + 1).where(Turn.conversation_id == conversation_id))


def add_turn(db: Session, *, conversation_id: UUID, seq: int, speaker: str, text: str,
             language_code: str, is_code_switched: bool, audio_asset_id: UUID | None = None) -> Turn:
    turn = Turn(conversation_id=conversation_id, seq=seq, speaker=speaker, text=text, language_code=language_code,
                is_code_switched=is_code_switched, audio_asset_id=audio_asset_id)
    db.add(turn)
    db.flush()
    db.refresh(turn)
    return turn


def list_turns(db: Session, *, conversation_id: UUID, after_seq: int, limit: int) -> list[Turn]:
    stmt = (select(Turn).where(Turn.conversation_id == conversation_id, Turn.seq > after_seq)
            .order_by(Turn.seq).limit(limit + 1))   # served by the unique (conversation_id, seq) index
    return list(db.scalars(stmt))


def get_turn(db: Session, *, conversation_id: UUID, turn_id: UUID) -> Turn | None:
    return db.scalar(select(Turn).where(Turn.id == turn_id, Turn.conversation_id == conversation_id))
