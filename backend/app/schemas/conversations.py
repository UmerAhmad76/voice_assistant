"""HTTP contracts for conversations and turns. Clients can never set speaker, seq, owner or timestamps."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.enums import ConversationStatus, Domain


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: Domain


class ConversationEnd(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["completed", "abandoned"] = "completed"


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    domain: str
    status: str
    started_at: datetime
    ended_at: datetime | None
    updated_at: datetime


class ConversationPage(BaseModel):
    items: list[ConversationOut]
    next_cursor: str | None   # pass back as ?cursor= to get the next page; null = no more


class TurnCreate(BaseModel):
    """A user utterance as text. (Audio upload + STT arrive with the AI-pipeline step.)"""
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=4000)
    language_code: str = Field(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")   # checked against `languages` table
    is_code_switched: bool = False

    @field_validator("text")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("text must not be blank")
        return v


class TurnOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    seq: int
    speaker: str
    text: str
    language_code: str
    is_code_switched: bool
    has_audio: bool
    created_at: datetime


class TurnPage(BaseModel):
    items: list[TurnOut]
    next_after_seq: int | None   # pass back as ?after_seq= ; null = no more


class LanguageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    direction: str
