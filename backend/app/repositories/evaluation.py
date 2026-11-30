"""SQL for evaluation datasets, samples, runs and results."""
from uuid import UUID

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.pagination import Cursor
from app.db.enums import RunStatus
from app.db.models import EvalDataset, EvalResult, EvalRun, EvalSample


def add_dataset(db: Session, *, name: str, description: str, domain: str, created_by: UUID) -> EvalDataset:
    row = EvalDataset(name=name, description=description, domain=domain, created_by=created_by)
    db.add(row)
    db.flush()
    db.refresh(row)
    return row


def get_dataset(db: Session, dataset_id: UUID) -> EvalDataset | None:
    return db.get(EvalDataset, dataset_id)


def list_datasets(db: Session, cursor: Cursor | None, limit: int) -> list[EvalDataset]:
    stmt = select(EvalDataset)
    if cursor:
        stmt = stmt.where(tuple_(EvalDataset.created_at, EvalDataset.id) < tuple_(cursor.ts, cursor.id))
    return list(db.scalars(stmt.order_by(EvalDataset.created_at.desc(), EvalDataset.id.desc()).limit(limit + 1)))


def add_sample(db: Session, *, dataset_id: UUID, audio_asset_id: UUID, reference_text: str, reference_script: str,
               language_profile: str) -> EvalSample:
    row = EvalSample(dataset_id=dataset_id, audio_asset_id=audio_asset_id, reference_text=reference_text,
                     reference_script=reference_script, language_profile=language_profile)
    db.add(row)
    db.flush()
    db.refresh(row)
    return row


def list_samples(db: Session, dataset_id: UUID, after: UUID | None, limit: int) -> list[EvalSample]:
    stmt = select(EvalSample).where(EvalSample.dataset_id == dataset_id)
    if after:
        stmt = stmt.where(EvalSample.id > after)
    return list(db.scalars(stmt.order_by(EvalSample.id).limit(limit + 1)))


def count_samples(db: Session, dataset_id: UUID) -> int:
    return db.scalar(select(func.count()).select_from(EvalSample).where(EvalSample.dataset_id == dataset_id))


def add_run(db: Session, *, dataset_id: UUID, model_id: UUID, normalization: str, created_by: UUID) -> EvalRun:
    row = EvalRun(dataset_id=dataset_id, model_id=model_id, normalization=normalization, created_by=created_by)
    db.add(row)
    db.flush()
    db.refresh(row)
    return row


def get_run(db: Session, run_id: UUID) -> EvalRun | None:
    return db.get(EvalRun, run_id)


def list_runs(db: Session, dataset_id: UUID, cursor: Cursor | None, limit: int) -> list[EvalRun]:
    stmt = select(EvalRun).where(EvalRun.dataset_id == dataset_id)
    if cursor:
        stmt = stmt.where(tuple_(EvalRun.created_at, EvalRun.id) < tuple_(cursor.ts, cursor.id))
    return list(db.scalars(stmt.order_by(EvalRun.created_at.desc(), EvalRun.id.desc()).limit(limit + 1)))


def pending_samples(db: Session, run_id: UUID, dataset_id: UUID, limit: int) -> list[EvalSample]:
    """Samples of the run's dataset that have no result yet: lets a retried job resume where it stopped."""
    done = select(EvalResult.sample_id).where(EvalResult.run_id == run_id, EvalResult.sample_id == EvalSample.id).exists()
    return list(db.scalars(select(EvalSample).where(EvalSample.dataset_id == dataset_id, ~done)
                           .order_by(EvalSample.id).limit(limit)))


def add_result(db: Session, **values) -> bool:
    """Idempotent: a re-delivered job re-scoring a sample is a no-op (UNIQUE run_id+sample_id)."""
    # RETURNING, not rowcount: ORM-level INSERT reports rowcount == -1 with this driver.
    return db.scalar(insert(EvalResult).values(**values)
                     .on_conflict_do_nothing(index_elements=["run_id", "sample_id"]).returning(EvalResult.sample_id)) is not None


def finish_run(db: Session, run_id: UUID, status: RunStatus) -> None:
    db.execute(update(EvalRun).where(EvalRun.id == run_id, EvalRun.status == RunStatus.RUNNING.value)
               .values(status=status.value, finished_at=func.now()))


def results_page(db: Session, run_id: UUID, after: UUID | None, limit: int) -> list[EvalResult]:
    stmt = select(EvalResult).where(EvalResult.run_id == run_id)   # served by unique (run_id, sample_id)
    if after:
        stmt = stmt.where(EvalResult.sample_id > after)
    return list(db.scalars(stmt.order_by(EvalResult.sample_id).limit(limit + 1)))


def summary(db: Session, run_id: UUID) -> dict:
    errors = EvalResult.substitutions + EvalResult.deletions + EvalResult.insertions
    n, words, errs, latency, cer = db.execute(select(
        func.count(), func.coalesce(func.sum(EvalResult.ref_words), 0), func.coalesce(func.sum(errors), 0),
        func.avg(EvalResult.latency_ms), func.avg(EvalResult.cer)).where(EvalResult.run_id == run_id)).one()
    by_profile = db.execute(select(
        EvalSample.language_profile, func.count(), func.sum(EvalResult.ref_words), func.sum(errors))
        .join(EvalSample, EvalSample.id == EvalResult.sample_id)
        .where(EvalResult.run_id == run_id).group_by(EvalSample.language_profile)).all()
    return {"samples_scored": n, "ref_words": int(words), "word_errors": int(errs),
            "mean_latency_ms": float(latency) if latency is not None else None,
            "mean_cer": float(cer) if cer is not None else None,
            "by_language_profile": {p: {"samples": c, "ref_words": int(w), "word_errors": int(e)}
                                    for p, c, w, e in by_profile}}
