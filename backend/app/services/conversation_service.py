"""Conversation rules and the AUTHORIZATION POLICY (one place):
  * end_user   : read/write only their OWN conversations; anyone else's id looks like 'not found' (404).
  * operator/admin : may READ any conversation (support/audit); every such read is logged. They never WRITE
                 into someone else's conversation.
  * rater / anonymous : no access (enforced at the router).
Privacy: utterance text is never written to logs, only ids."""
import logging
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Cursor, decode_cursor, encode_cursor
from app.db.enums import ConversationStatus, Speaker, UserRole
from app.db.models import Conversation, Turn, User
from app.repositories import audio as audio_repo
from app.repositories import conversations as repo
from app.repositories import languages as languages_repo
from app.schemas.conversations import ConversationCreate, ConversationOut, TurnCreate, TurnOut
from app.services import idempotency

logger = logging.getLogger("app.conversations")

STAFF_ROLES = {UserRole.OPERATOR.value, UserRole.ADMIN.value}
MAX_TURNS_PER_CONVERSATION = 500   # abuse/runaway guard; module-level so tests can lower it


def _read_scope(user: User) -> UUID | None:
    """None = unrestricted read (staff). Otherwise rows are restricted to the user's own."""
    return None if user.role in STAFF_ROLES else user.id


def _audit_if_foreign(user: User, conversation: Conversation, action: str) -> None:
    if conversation.user_id != user.id:
        logger.info("conversation.staff_access", extra={"fields": {
            "actor_id": str(user.id), "actor_role": user.role, "owner_id": str(conversation.user_id),
            "conversation_id": str(conversation.id), "action": action}})


def _get_readable(db: Session, user: User, conversation_id: UUID, action: str) -> Conversation:
    conv = repo.get(db, conversation_id, owner_id=_read_scope(user))
    if conv is None:
        raise NotFoundError("Conversation not found")   # same answer for 'missing' and 'not yours'
    _audit_if_foreign(user, conv, action)
    return conv


def create_conversation(db: Session, *, user: User, idem_key: str, data: ConversationCreate) -> idempotency.IdempotentResult:
    fingerprint = idempotency.request_hash("conversations.create", data.model_dump(mode="json"))

    def handler():
        conv = repo.add(db, user_id=user.id, domain=data.domain.value)
        logger.info("conversation.created", extra={"fields": {"user_id": str(user.id), "conversation_id": str(conv.id),
                                                              "domain": conv.domain}})
        return 201, ConversationOut.model_validate(conv).model_dump(mode="json")

    return idempotency.execute_once(db, user_id=user.id, key=idem_key, fingerprint=fingerprint, handler=handler)


def append_turn(db: Session, conversation: Conversation, *, speaker: Speaker, text: str,
                language_code: str, is_code_switched: bool, audio_asset_id: UUID | None = None) -> Turn:
    """Shared by the HTTP endpoint (speaker=user) and, later, the AI pipeline (speaker=assistant).
    Caller must hold the conversation row lock and must not have committed."""
    if conversation.status != ConversationStatus.ACTIVE.value:
        raise ConflictError("Conversation has ended", code="CONVERSATION_NOT_ACTIVE")
    if not languages_repo.exists(db, language_code):
        raise BadRequestError("Unsupported language", code="UNKNOWN_LANGUAGE", details={"language_code": language_code})
    seq = repo.next_seq(db, conversation.id)
    if seq > MAX_TURNS_PER_CONVERSATION:
        raise ConflictError("Conversation reached its turn limit", code="CONVERSATION_TURN_LIMIT")
    turn = repo.add_turn(db, conversation_id=conversation.id, seq=seq, speaker=speaker.value, text=text,
                         language_code=language_code, is_code_switched=is_code_switched,
                         audio_asset_id=audio_asset_id)
    repo.touch(db, conversation.id)
    return turn


def add_user_turn(db: Session, *, user: User, conversation_id: UUID, idem_key: str,
                  data: TurnCreate) -> idempotency.IdempotentResult:
    fingerprint = idempotency.request_hash(f"turns.add:{conversation_id}", data.model_dump(mode="json"))

    def handler():
        # WRITE path: always scoped to the owner, even for staff (a 404 for everyone else).
        conv = repo.get(db, conversation_id, owner_id=user.id, for_update=True)
        if conv is None:
            raise NotFoundError("Conversation not found")
        turn = append_turn(db, conv, speaker=Speaker.USER, text=data.text, language_code=data.language_code,
                           is_code_switched=data.is_code_switched)
        logger.info("turn.added", extra={"fields": {"user_id": str(user.id), "conversation_id": str(conv.id),
                                                    "seq": turn.seq, "language": turn.language_code}})
        return 201, TurnOut.model_validate(turn).model_dump(mode="json")

    return idempotency.execute_once(db, user_id=user.id, key=idem_key, fingerprint=fingerprint, handler=handler)


def end_conversation(db: Session, *, user: User, conversation_id: UUID, outcome: str) -> Conversation:
    """Naturally idempotent (it sets a constant), so no key is needed: repeating it returns the same state."""
    ended = repo.end_active(db, conversation_id=conversation_id, owner_id=user.id, outcome=outcome)
    if ended is None:
        conv = repo.get(db, conversation_id, owner_id=user.id)
        if conv is None:
            raise NotFoundError("Conversation not found")
        if conv.status == outcome:
            return conv
        raise ConflictError(f"Conversation already ended as '{conv.status}'", code="CONVERSATION_ALREADY_ENDED")
    repo.abandon_pending_clarifications(db, conversation_id)
    db.commit()
    logger.info("conversation.ended", extra={"fields": {"user_id": str(user.id), "conversation_id": str(conversation_id),
                                                        "outcome": outcome}})
    return ended


def get_conversation(db: Session, *, user: User, conversation_id: UUID) -> Conversation:
    return _get_readable(db, user, conversation_id, "read")


def list_conversations(db: Session, *, user: User, status: str | None, domain: str | None,
                       cursor: str | None, limit: int, mine: bool = False) -> tuple[list[Conversation], str | None]:
    parsed: Cursor | None = decode_cursor(cursor) if cursor else None
    rows = repo.list_page(db, owner_id=user.id if mine else _read_scope(user), status=status, domain=domain, cursor=parsed, limit=limit)
    page, has_more = rows[:limit], len(rows) > limit
    if user.role in STAFF_ROLES:
        logger.info("conversation.staff_access", extra={"fields": {"actor_id": str(user.id), "actor_role": user.role,
                                                                   "action": "list", "returned": len(page)}})
    next_cursor = encode_cursor(page[-1].started_at, page[-1].id) if has_more else None
    return page, next_cursor


def list_turns(db: Session, *, user: User, conversation_id: UUID, after_seq: int, limit: int) -> tuple[list[Turn], int | None]:
    conv = _get_readable(db, user, conversation_id, "read_turns")
    rows = repo.list_turns(db, conversation_id=conv.id, after_seq=after_seq, limit=limit)
    page, has_more = rows[:limit], len(rows) > limit
    return page, (page[-1].seq if has_more else None)


def get_turn_audio(db: Session, *, user: User, conversation_id: UUID, turn_id: UUID, storage) -> bytes:
    """Audio of one turn. Authorization is the CONVERSATION's (owner, or audited staff read): audio assets are
    shared by content, so they carry no owner of their own."""
    from app.storage.base import key_from_uri
    conv = _get_readable(db, user, conversation_id, "read_audio")
    turn = repo.get_turn(db, conversation_id=conv.id, turn_id=turn_id)
    asset = audio_repo.get(db, turn.audio_asset_id) if turn and turn.audio_asset_id else None
    if asset is None:
        raise NotFoundError("Audio not found")
    try:
        return storage.get(key_from_uri(asset.storage_uri))
    except FileNotFoundError as exc:
        raise NotFoundError("Audio not found") from exc
