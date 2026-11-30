"""Executes one evaluation run inside the worker: transcribe each unscored sample, compute WER/CER, store the
result. Progress is committed PER SAMPLE and writes are idempotent, so a crashed/retried job resumes exactly where
it stopped and never double-counts. The lease is refreshed after every sample (a heartbeat) so a long run is not
mistaken for a dead worker."""
import logging
from collections.abc import Callable
from uuid import UUID

from app.core.config import Settings
from app.db.enums import RunStatus
from app.eval.metrics import char_edits, word_edits
from app.ml import registry
from app.ml.calls import call_provider
from app.ml.types import ProviderRejected
from app.repositories import audio as audio_repo
from app.repositories import evaluation as eval_repo
from app.repositories import jobs as jobs_repo
from app.repositories import model_registry as registry_repo
from app.services.job_errors import LeaseLost, PermanentFailure
from app.storage.base import AudioStorage, key_from_uri

logger = logging.getLogger("app.eval")
BATCH = 10
MAX_RATE = 999.0   # fits numeric(7,4); WER above 1.0 is possible but never this large in practice


def process_eval_run(session_factory: Callable, storage: AudioStorage, settings: Settings, job_id: UUID, worker_id: str) -> None:
    with session_factory() as db:
        job = jobs_repo.lock_mine(db, job_id, worker_id)
        if job is None:
            raise LeaseLost()
        run = eval_repo.get_run(db, job.eval_run_id)
        model = registry_repo.get(db, run.model_id)
        if model is None or model.status != "active":
            raise PermanentFailure("MODEL_NOT_ACTIVE")
        spec = registry_repo.to_spec(model)
        run_id, dataset_id, normalization = run.id, run.dataset_id, run.normalization
    try:
        stt = registry.stt_for(spec)
    except LookupError as exc:
        raise PermanentFailure("PROVIDER_NOT_CONFIGURED") from exc

    scored = 0
    while True:
        with session_factory() as db:
            batch = []
            for sample in eval_repo.pending_samples(db, run_id, dataset_id, BATCH):
                asset = audio_repo.get(db, sample.audio_asset_id)
                batch.append((sample.id, asset.storage_uri, sample.reference_text, sample.language_profile))
        if not batch:
            break
        inserted = 0
        for sample_id, uri, reference, profile in batch:
            audio = storage.get(key_from_uri(uri))
            hint = profile if profile in ("ur", "en") else None     # 'mixed' => let the model decide
            try:
                out, latency = call_provider("stt", spec.provider, stt.transcribe, audio, language_hint=hint,
                                             timeout=settings.provider_timeout_s)
                hypothesis = out.transcript
            except ProviderRejected:
                hypothesis, latency = "", 0       # the model produced nothing: every reference word counts as deleted
            words = word_edits(reference, hypothesis, normalization)
            chars = char_edits(reference, hypothesis, normalization)
            with session_factory() as db:
                if not jobs_repo.heartbeat(db, job_id, worker_id):
                    raise LeaseLost()
                inserted += eval_repo.add_result(
                    db, run_id=run_id, sample_id=sample_id, dataset_id=dataset_id, hypothesis_text=hypothesis[:4000],
                    ref_words=words.ref_len, substitutions=words.substitutions, deletions=words.deletions,
                    insertions=words.insertions, wer=min(round(words.rate, 4), MAX_RATE),
                    cer=min(round(chars.rate, 4), MAX_RATE), latency_ms=latency)
                db.commit()
            scored += 1
        if inserted == 0:
            # Every sample of a non-empty batch was already scored, yet the query still offers them: a bug or an
            # inconsistent database. Looping forever would hang the worker, so stop loudly instead.
            raise PermanentFailure("EVAL_NO_PROGRESS")

    with session_factory() as db:
        if jobs_repo.lock_mine(db, job_id, worker_id) is None:
            raise LeaseLost()
        eval_repo.finish_run(db, run_id, RunStatus.COMPLETED)
        jobs_repo.finish_succeeded(db, job_id, worker_id)
        db.commit()
    logger.info("eval_run.completed", extra={"fields": {"run_id": str(run_id), "scored_this_attempt": scored}})
