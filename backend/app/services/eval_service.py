"""Evaluation management (operator/admin): datasets, labelled samples, runs, and the corpus-level report."""
import hashlib
import logging
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audio.wav import inspect_wav
from app.core.config import Settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import decode_cursor, encode_cursor
from app.db.models import EvalDataset, User
from app.eval.metrics import NORMALIZERS
from app.repositories import audio as audio_repo
from app.repositories import evaluation as repo
from app.repositories import jobs as jobs_repo
from app.repositories import model_registry as registry_repo
from app.schemas.evaluation import (
    DatasetCreate, ProfileStats, ResultOut, ResultPage, RunCreate, RunOut, RunSummary, SampleOut,
)
from app.schemas.jobs import JobOut
from app.services import idempotency
from app.storage.base import AudioStorage, audio_key

logger = logging.getLogger("app.eval")
MAX_REFERENCE_CHARS = 2000   # bounds the O(n*m) edit-distance cost


def _constraint(exc: IntegrityError) -> str | None:
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)


def create_dataset(db: Session, *, user: User, data: DatasetCreate) -> EvalDataset:
    try:
        row = repo.add_dataset(db, name=data.name, description=data.description, domain=data.domain.value, created_by=user.id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _constraint(exc) != "uq_eval_datasets_name":
            raise
        raise ConflictError("A dataset with this name already exists", code="DATASET_NAME_TAKEN") from exc
    logger.info("eval_dataset.created", extra={"fields": {"dataset_id": str(row.id), "user_id": str(user.id)}})
    return row


def list_datasets(db: Session, *, cursor: str | None, limit: int):
    rows = repo.list_datasets(db, decode_cursor(cursor) if cursor else None, limit)
    page = rows[:limit]
    return page, (encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None)


def _dataset(db: Session, dataset_id: UUID) -> EvalDataset:
    ds = repo.get_dataset(db, dataset_id)
    if ds is None:
        raise NotFoundError("Dataset not found")
    return ds


def add_sample(db: Session, *, user: User, dataset_id: UUID, idem_key: str, audio: bytes, reference_text: str,
               reference_script: str, language_profile: str, storage: AudioStorage, settings: Settings):
    reference_text = reference_text.strip()
    if not reference_text or len(reference_text) > MAX_REFERENCE_CHARS:
        raise BadRequestError(f"reference_text must be 1-{MAX_REFERENCE_CHARS} characters", code="INVALID_REFERENCE")
    # Both scoring recipes must leave at least one word, or WER would be undefined for that sample.
    if any(not norm(reference_text).split() for norm in NORMALIZERS.values()):
        raise BadRequestError("reference_text has no scorable words", code="INVALID_REFERENCE")
    info = inspect_wav(audio, max_seconds=settings.audio_max_seconds, min_rate=settings.audio_min_sample_rate,
                       max_rate=settings.audio_max_sample_rate)
    sha = hashlib.sha256(audio).hexdigest()
    uri = storage.put(audio_key(sha), audio)
    fingerprint = idempotency.request_hash(f"eval.samples.add:{dataset_id}", {
        "sha256": sha, "text": reference_text, "script": reference_script, "profile": language_profile})

    def handler():
        _dataset(db, dataset_id)
        asset = audio_repo.get_or_create(db, sha256=sha, storage_uri=uri, mime_type="audio/wav",
                                         sample_rate_hz=info.sample_rate_hz, duration_ms=info.duration_ms,
                                         size_bytes=len(audio))
        try:
            with db.begin_nested():
                sample = repo.add_sample(db, dataset_id=dataset_id, audio_asset_id=asset.id, reference_text=reference_text,
                                         reference_script=reference_script, language_profile=language_profile)
        except IntegrityError as exc:
            if _constraint(exc) != "uq_eval_samples_dataset_id_audio_asset_id":
                raise
            raise ConflictError("This audio is already in the dataset", code="AUDIO_ALREADY_IN_DATASET") from exc
        return 201, SampleOut.model_validate(sample).model_dump(mode="json")

    return idempotency.execute_once(db, user_id=user.id, key=idem_key, fingerprint=fingerprint, handler=handler)


def list_samples(db: Session, *, dataset_id: UUID, after: UUID | None, limit: int):
    _dataset(db, dataset_id)
    rows = repo.list_samples(db, dataset_id, after, limit)
    page = rows[:limit]
    return page, (page[-1].id if len(rows) > limit else None)


def create_run(db: Session, *, user: User, idem_key: str, data: RunCreate, settings: Settings):
    fingerprint = idempotency.request_hash("eval.runs.create", data.model_dump(mode="json"))

    def handler():
        _dataset(db, data.dataset_id)
        model = registry_repo.get(db, data.model_id)
        if model is None:
            raise NotFoundError("Model not found")
        if model.kind != "stt" or model.status != "active":
            raise BadRequestError("Model must be an active STT model", code="MODEL_NOT_USABLE")
        if repo.count_samples(db, data.dataset_id) == 0:
            raise BadRequestError("Dataset has no samples", code="EMPTY_DATASET")
        run = repo.add_run(db, dataset_id=data.dataset_id, model_id=data.model_id, normalization=data.normalization,
                           created_by=user.id)
        job = jobs_repo.add_eval_run(db, user_id=user.id, eval_run_id=run.id, max_attempts=settings.job_max_attempts)
        logger.info("eval_run.queued", extra={"fields": {"run_id": str(run.id), "job_id": str(job.id),
                                                         "user_id": str(user.id)}})
        return 202, JobOut.model_validate(job).model_dump(mode="json")

    return idempotency.execute_once(db, user_id=user.id, key=idem_key, fingerprint=fingerprint, handler=handler)


def get_run_summary(db: Session, run_id: UUID) -> RunSummary:
    run = repo.get_run(db, run_id)
    if run is None:
        raise NotFoundError("Run not found")
    s = repo.summary(db, run_id)
    total = repo.count_samples(db, run.dataset_id)
    corpus = (s["word_errors"] / s["ref_words"]) if s["ref_words"] else None
    profiles = {p: ProfileStats(samples=v["samples"], ref_words=v["ref_words"], word_errors=v["word_errors"],
                                wer=(v["word_errors"] / v["ref_words"]) if v["ref_words"] else None)
                for p, v in s["by_language_profile"].items()}
    return RunSummary(run=RunOut.model_validate(run), progress_done=s["samples_scored"], progress_total=total,
                      samples_scored=s["samples_scored"], corpus_wer=corpus, mean_cer=s["mean_cer"],
                      mean_latency_ms=s["mean_latency_ms"], by_language_profile=profiles)


def list_runs(db: Session, *, dataset_id: UUID, cursor: str | None, limit: int):
    _dataset(db, dataset_id)
    rows = repo.list_runs(db, dataset_id, decode_cursor(cursor) if cursor else None, limit)
    page = rows[:limit]
    return page, (encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None)


def list_results(db: Session, *, run_id: UUID, after: UUID | None, limit: int) -> ResultPage:
    if repo.get_run(db, run_id) is None:
        raise NotFoundError("Run not found")
    rows = repo.results_page(db, run_id, after, limit)
    page = rows[:limit]
    return ResultPage(items=[ResultOut.model_validate(r) for r in page],
                      next_after=page[-1].sample_id if len(rows) > limit else None)
