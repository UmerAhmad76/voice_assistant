"""Conversation + turn endpoints. Access: end_user / operator / admin (rater and anonymous are denied)."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status
from fastapi.responses import JSONResponse

from app.api.deps import DbSession, require_roles
from app.api.responses import idempotent_response
from app.db.enums import ConversationStatus, Domain, UserRole
from app.db.models import User
from app.schemas.conversations import (
    ConversationCreate, ConversationEnd, ConversationOut, ConversationPage, TurnCreate, TurnOut, TurnPage,
)
from app.services import conversation_service as service

ConversationUser = Annotated[User, Depends(require_roles(UserRole.END_USER, UserRole.OPERATOR, UserRole.ADMIN))]
# Client-generated unique value (a UUID is ideal). Retrying the SAME request with the SAME key is safe.
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128,
                                       pattern=r"^[A-Za-z0-9_\-]+$")]

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
def create_conversation(body: ConversationCreate, db: DbSession, user: ConversationUser,
                        idempotency_key: IdempotencyKey) -> JSONResponse:
    return idempotent_response(service.create_conversation(db, user=user, idem_key=idempotency_key, data=body))


@router.get("", response_model=ConversationPage)
def list_conversations(
    db: DbSession, user: ConversationUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,             # every list is bounded
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    conversation_status: Annotated[ConversationStatus | None, Query(alias="status")] = None,
    domain: Domain | None = None,
    mine: bool = False,
) -> ConversationPage:
    rows, next_cursor = service.list_conversations(
        db, user=user, status=conversation_status.value if conversation_status else None,
        domain=domain.value if domain else None, cursor=cursor, limit=limit, mine=mine)
    return ConversationPage(items=[ConversationOut.model_validate(r) for r in rows], next_cursor=next_cursor)


@router.get("/{conversation_id}", response_model=ConversationOut)
def get_conversation(conversation_id: UUID, db: DbSession, user: ConversationUser) -> ConversationOut:
    return ConversationOut.model_validate(service.get_conversation(db, user=user, conversation_id=conversation_id))


@router.post("/{conversation_id}/end", response_model=ConversationOut)
def end_conversation(conversation_id: UUID, body: ConversationEnd, db: DbSession, user: ConversationUser) -> ConversationOut:
    ended = service.end_conversation(db, user=user, conversation_id=conversation_id, outcome=body.outcome)
    return ConversationOut.model_validate(ended)


@router.post("/{conversation_id}/turns", response_model=TurnOut, status_code=status.HTTP_201_CREATED)
def add_turn(conversation_id: UUID, body: TurnCreate, db: DbSession, user: ConversationUser,
             idempotency_key: IdempotencyKey) -> JSONResponse:
    return idempotent_response(service.add_user_turn(db, user=user, conversation_id=conversation_id,
                                          idem_key=idempotency_key, data=body))


@router.get("/{conversation_id}/turns", response_model=TurnPage)
def list_turns(
    conversation_id: UUID, db: DbSession, user: ConversationUser,
    after_seq: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> TurnPage:
    rows, next_after = service.list_turns(db, user=user, conversation_id=conversation_id, after_seq=after_seq, limit=limit)
    return TurnPage(items=[TurnOut.model_validate(r) for r in rows], next_after_seq=next_after)
