"""STT evaluation (operators/admins): datasets -> labelled samples -> runs -> WER/CER report."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from starlette.concurrency import run_in_threadpool

from app.api.deps import DbSession, StaffUser, get_audio_storage
from app.api.responses import idempotent_response, read_capped
from app.api.v1.conversations import IdempotencyKey
from app.core.config import get_settings
from app.db.enums import LanguageProfile, Script
from app.schemas.evaluation import (
    DatasetCreate, DatasetOut, DatasetPage, ResultPage, RunCreate, RunOut, RunPage, RunSummary, SampleOut, SamplePage,
)
from app.schemas.jobs import JobOut
from app.services import eval_service as service
from app.storage.base import AudioStorage

router = APIRouter(prefix="/eval", tags=["evaluation"])


@router.post("/datasets", response_model=DatasetOut, status_code=status.HTTP_201_CREATED)
def create_dataset(body: DatasetCreate, db: DbSession, user: StaffUser) -> DatasetOut:
    return DatasetOut.model_validate(service.create_dataset(db, user=user, data=body))


@router.get("/datasets", response_model=DatasetPage)
def list_datasets(db: DbSession, _user: StaffUser, limit: Annotated[int, Query(ge=1, le=100)] = 50,
                  cursor: Annotated[str | None, Query(max_length=512)] = None) -> DatasetPage:
    rows, nxt = service.list_datasets(db, cursor=cursor, limit=limit)
    return DatasetPage(items=[DatasetOut.model_validate(r) for r in rows], next_cursor=nxt)


@router.post("/datasets/{dataset_id}/samples", response_model=SampleOut, status_code=status.HTTP_201_CREATED)
async def add_sample(
    dataset_id: UUID, db: DbSession, user: StaffUser, idempotency_key: IdempotencyKey,
    storage: Annotated[AudioStorage, Depends(get_audio_storage)], audio: Annotated[UploadFile, File()],
    reference_text: Annotated[str, Form(min_length=1, max_length=2000)],
    reference_script: Annotated[Script, Form()], language_profile: Annotated[LanguageProfile, Form()],
):
    settings = get_settings()
    data = await read_capped(audio, settings.audio_max_bytes)
    result = await run_in_threadpool(
        service.add_sample, db, user=user, dataset_id=dataset_id, idem_key=idempotency_key, audio=data,
        reference_text=reference_text, reference_script=reference_script.value, language_profile=language_profile.value,
        storage=storage, settings=settings)
    return idempotent_response(result)


@router.get("/datasets/{dataset_id}/samples", response_model=SamplePage)
def list_samples(dataset_id: UUID, db: DbSession, _user: StaffUser, after: UUID | None = None,
                 limit: Annotated[int, Query(ge=1, le=200)] = 100) -> SamplePage:
    rows, nxt = service.list_samples(db, dataset_id=dataset_id, after=after, limit=limit)
    return SamplePage(items=[SampleOut.model_validate(r) for r in rows], next_after=nxt)


@router.post("/runs", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def create_run(body: RunCreate, db: DbSession, user: StaffUser, idempotency_key: IdempotencyKey):
    """Queue a run (202). Poll GET /eval/runs/{eval_run_id} for progress and the report."""
    return idempotent_response(service.create_run(db, user=user, idem_key=idempotency_key, data=body,
                                                  settings=get_settings()))


@router.get("/datasets/{dataset_id}/runs", response_model=RunPage)
def list_runs(dataset_id: UUID, db: DbSession, _user: StaffUser, limit: Annotated[int, Query(ge=1, le=100)] = 50,
              cursor: Annotated[str | None, Query(max_length=512)] = None) -> RunPage:
    rows, nxt = service.list_runs(db, dataset_id=dataset_id, cursor=cursor, limit=limit)
    return RunPage(items=[RunOut.model_validate(r) for r in rows], next_cursor=nxt)


@router.get("/runs/{run_id}", response_model=RunSummary)
def get_run(run_id: UUID, db: DbSession, _user: StaffUser) -> RunSummary:
    return service.get_run_summary(db, run_id)


@router.get("/runs/{run_id}/results", response_model=ResultPage)
def list_results(run_id: UUID, db: DbSession, _user: StaffUser, after: UUID | None = None,
                 limit: Annotated[int, Query(ge=1, le=200)] = 100) -> ResultPage:
    return service.list_results(db, run_id=run_id, after=after, limit=limit)
