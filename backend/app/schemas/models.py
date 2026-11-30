from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.db.enums import ModelKind


class ModelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ModelKind
    name: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=50)
    provider: str = Field(min_length=1, max_length=50)
    # Non-secret tuning only (model size, device...). API keys belong in environment variables, not here.
    config: dict[str, Any] = Field(default_factory=dict)


class ModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    name: str
    version: str
    provider: str
    status: str
    config: dict[str, Any]        # secret-looking keys are redacted before this is built
    created_at: datetime


class RouteSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language_code: str = Field(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
    kind: Literal["stt", "tts"]
    priority: int = Field(ge=0, le=9)        # 0 = primary, 1.. = fallbacks tried in order
    model_id: UUID


class RouteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    language_code: str
    kind: str
    priority: int
    model_id: UUID
