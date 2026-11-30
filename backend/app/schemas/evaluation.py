from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.enums import Domain
from app.eval.metrics import NORMALIZERS


class DatasetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    domain: Domain

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v


class DatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str
    domain: str
    created_by: UUID
    created_at: datetime


class DatasetPage(BaseModel):
    items: list[DatasetOut]
    next_cursor: str | None


class SampleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dataset_id: UUID
    audio_asset_id: UUID
    reference_text: str
    reference_script: str
    language_profile: str
    created_at: datetime


class SamplePage(BaseModel):
    items: list[SampleOut]
    next_after: UUID | None


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: UUID
    model_id: UUID
    normalization: str = "urdu-v1"      # recipe applied to reference AND hypothesis before scoring

    @field_validator("normalization")
    @classmethod
    def _known(cls, v: str) -> str:
        if v not in NORMALIZERS:
            raise ValueError(f"normalization must be one of {sorted(NORMALIZERS)}")
        return v


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dataset_id: UUID
    model_id: UUID
    normalization: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    created_by: UUID


class RunPage(BaseModel):
    items: list[RunOut]
    next_cursor: str | None


class ProfileStats(BaseModel):
    samples: int
    ref_words: int
    word_errors: int
    wer: float | None


class RunSummary(BaseModel):
    run: RunOut
    progress_done: int
    progress_total: int
    samples_scored: int
    corpus_wer: float | None          # sum(S+D+I) / sum(reference words)  (NOT a mean of per-sample rates)
    mean_cer: float | None            # per-sample mean (character counts are not stored)
    mean_latency_ms: float | None
    by_language_profile: dict[str, ProfileStats]


class ResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sample_id: UUID
    hypothesis_text: str
    ref_words: int
    substitutions: int
    deletions: int
    insertions: int
    wer: float
    cer: float
    latency_ms: int


class ResultPage(BaseModel):
    items: list[ResultOut]
    next_after: UUID | None
