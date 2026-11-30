from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.db.enums import MosDimension


class RatingSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=500)


class RatingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    tts_output_id: UUID
    dimension: str
    score: int
    comment: str | None
    created_at: datetime


class MosTask(BaseModel):
    """What a rater sees: the audio id, language and the spoken text. NOT who the conversation belongs to."""
    tts_output_id: UUID
    language_code: str
    text: str


class MosTaskPage(BaseModel):
    dimension: MosDimension
    items: list[MosTask]
    next_after: UUID | None


class MosSummaryRow(BaseModel):
    model_id: UUID
    model_name: str
    language_code: str
    dimension: str
    ratings: int
    mean_score: float
