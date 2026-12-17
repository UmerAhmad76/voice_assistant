"""The audio-turn pipeline, in three strictly separated phases:
  1. LOAD    short DB transaction: read everything needed, then release the connection.
  2. THINK   no DB connection held: language-id -> STT (fallback chain) -> code-switch analysis ->
             clarify-or-reply -> TTS. All slow/third-party calls live here.
  3. PERSIST one DB transaction writes user turn, STT result, segments, clarification, assistant turn, TTS output
             and marks the job done TOGETHER (all or nothing). A crash anywhere before commit leaves no trace, so
             a retry cannot create duplicates."""
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.core.config import Settings
from app.core.errors import AppError
from app.db.enums import ClarificationReason, ConversationStatus, Speaker
from app.ml import registry
from app.ml.calls import call_provider
from app.ml.code_switch import dominant_language, is_code_switched, segment_by_script
from app.ml.replies import RuleBasedReplier, clarification_text, handoff_text
from app.ml.types import (
    ModelSpec, ProviderError, ProviderNotConfigured, ReplyGenerator, SttOutput, SttSegment, TtsOutput,
)
from app.repositories import audio as audio_repo
from app.repositories import conversations as conv_repo
from app.repositories import jobs as jobs_repo
from app.repositories import languages as languages_repo
from app.repositories import model_registry as registry_repo
from app.repositories import speech as speech_repo
from app.services import conversation_service
from app.services.job_errors import LeaseLost, PermanentFailure
from app.storage.base import AudioStorage, audio_key, key_from_uri

logger = logging.getLogger("app.pipeline")
MAX_TEXT = 4000   # same cap the HTTP API applies to text turns


def r3(x: float) -> float:
    """Clamp to [0,1] and round to the 3 decimals the DB stores, so decisions match what is persisted."""
    value = float(x)
    return round(max(0.0, min(1.0, value)), 3) if math.isfinite(value) else 0.0


@dataclass
class _Ctx:
    job_id: UUID
    conversation_id: UUID
    domain: str
    language_hint: str | None
    audio_asset_id: UUID
    audio_ms: int
    audio: bytes
    consecutive_clarifications: int
    history: list[tuple[str, str]]
    routes: dict[tuple[str, str], list[ModelSpec]]
    lid_spec: ModelSpec | None
    supported: set[str]


@dataclass
class _Clarify:
    reason: str
    confidence: float
    threshold: float


@dataclass
class _Decision:
    transcript: str
    segments: list[SttSegment]
    detected_language: str
    language_confidence: float
    stt_confidence: float
    stt_model_id: UUID
    stt_latency_ms: int
    user_language: str
    code_switched: bool
    clarify: _Clarify | None
    assistant_text: str
    assistant_language: str
    tts: TtsOutput | None = None
    tts_model_id: UUID | None = None
    tts_latency_ms: int = 0
    notes: dict[str, Any] = field(default_factory=dict)


@dataclass
class PipelineResult:
    user_turn_id: UUID
    assistant_turn_id: UUID
    clarification: str | None
    code_switched: bool
    tts_degraded: bool


class AudioTurnPipeline:
    def __init__(self, session_factory: Callable, storage: AudioStorage, settings: Settings,
                 replier: ReplyGenerator | None = None) -> None:
        self.session_factory, self.storage, self.s = session_factory, storage, settings
        self.replier = replier or RuleBasedReplier()

    def run(self, job_id: UUID, worker_id: str) -> PipelineResult:
        ctx = self._load(job_id, worker_id)
        decision = self._think(ctx)
        return self._persist(ctx, decision, worker_id)

    # ------------------------------------------------------------------ 1. LOAD
    def _load(self, job_id: UUID, worker_id: str) -> _Ctx:
        with self.session_factory() as db:
            job = jobs_repo.lock_mine(db, job_id, worker_id)
            if job is None:
                raise LeaseLost()
            conv = conv_repo.get(db, job.conversation_id, owner_id=None)
            if conv is None or conv.status != ConversationStatus.ACTIVE.value:
                raise PermanentFailure("CONVERSATION_NOT_ACTIVE")
            asset = audio_repo.get(db, job.audio_asset_id)
            if asset is None:
                raise PermanentFailure("AUDIO_MISSING")
            ctx = _Ctx(
                job_id=job.id, conversation_id=conv.id, domain=conv.domain, language_hint=job.language_hint,
                audio_asset_id=asset.id, audio_ms=asset.duration_ms, audio=b"",
                consecutive_clarifications=speech_repo.consecutive_clarifications(db, conv.id),
                history=speech_repo.recent_turns(db, conv.id, self.s.history_turns),
                routes=registry_repo.active_routes(db), lid_spec=registry_repo.active_language_id(db),
                supported={l.code for l in languages_repo.list_all(db)})
            uri = asset.storage_uri
        try:
            ctx.audio = self.storage.get(key_from_uri(uri))
        except FileNotFoundError as exc:
            raise PermanentFailure("AUDIO_MISSING") from exc
        return ctx

    # ------------------------------------------------------------------ 2. THINK
    def _chain(self, kind: str, candidates: list[ModelSpec], build: Callable[[ModelSpec], tuple[Callable, tuple, dict]]):
        """Try the primary model, then fallbacks. Returns (result, spec, latency_ms)."""
        last: ProviderError | None = None
        for spec in candidates:
            try:
                fn, args, kwargs = build(spec)
                result, ms = call_provider(kind, spec.provider, fn, *args, timeout=self.s.provider_timeout_s, **kwargs)
                return result, spec, ms
            except LookupError as exc:   # registry has no such provider
                last = ProviderNotConfigured(str(exc))
            except ProviderError as exc:
                last = exc
            logger.warning("pipeline.fallback", extra={"fields": {"kind": kind, "model": spec.name, "code": last.code}})
        assert last is not None
        raise last

    def _think(self, ctx: _Ctx) -> _Decision:
        s = self.s
        # --- language: explicit hint > language-id model > configured default ---
        route_lang = stt_hint = ctx.language_hint
        if route_lang is None and ctx.lid_spec is not None:
            try:
                guess, _, _ = self._chain("language_id", [ctx.lid_spec],
                                          lambda sp: (registry.language_id_for(sp).detect, (ctx.audio,), {}))
                if guess.language in ctx.supported and r3(guess.confidence) >= r3(s.language_confidence_threshold):
                    route_lang = stt_hint = guess.language
            except ProviderError as exc:   # language-id is an optimisation: degrade, never fail the turn
                logger.warning("pipeline.language_id_degraded", extra={"fields": {"code": exc.code}})
        route_lang = route_lang or s.default_stt_language

        # --- STT (primary, then fallbacks) ---
        stt_candidates = ctx.routes.get(("stt", route_lang)) or []
        if not stt_candidates:
            raise PermanentFailure("NO_STT_MODEL")
        output, stt_spec, stt_ms = self._chain(
            "stt", stt_candidates, lambda sp: (registry.stt_for(sp).transcribe, (ctx.audio,), {"language_hint": stt_hint}))
        transcript, segments, detected, lang_conf, stt_conf = self._clean(output, ctx)
        user_lang = dominant_language(segments, fallback=detected)
        code_switched = is_code_switched(segments)

        # --- clarify or answer ---
        clarify, text, reply_lang = None, "", user_lang
        exhausted = ctx.consecutive_clarifications >= s.max_consecutive_clarifications
        if not exhausted and stt_conf < r3(s.stt_confidence_threshold):
            clarify = _Clarify(ClarificationReason.LOW_STT_CONFIDENCE.value, stt_conf, r3(s.stt_confidence_threshold))
        elif (not exhausted and ctx.language_hint is None and lang_conf < r3(s.language_confidence_threshold)):
            clarify = _Clarify(ClarificationReason.LOW_LANGUAGE_CONFIDENCE.value, lang_conf, r3(s.language_confidence_threshold))
        if clarify is not None:
            text = clarification_text(clarify.reason, user_lang)
        elif exhausted and (stt_conf < r3(s.stt_confidence_threshold) or (ctx.language_hint is None and lang_conf < r3(s.language_confidence_threshold))):
            text = handoff_text(user_lang)
        else:
            reply = self.replier.reply(domain=ctx.domain, language=user_lang, user_text=transcript, history=ctx.history)
            reply_lang, intent_conf = reply.language, r3(reply.intent_confidence)
            if intent_conf < r3(s.intent_confidence_threshold):
                if exhausted:
                    text = handoff_text(reply_lang)     # stop looping: hand over instead of asking again
                else:
                    clarify = _Clarify(ClarificationReason.AMBIGUOUS_INTENT.value, intent_conf, r3(s.intent_confidence_threshold))
                    text = clarification_text(clarify.reason, reply_lang)
            else:
                text = reply.text

        decision = _Decision(transcript, segments, detected, lang_conf, stt_conf, stt_spec.id, stt_ms, user_lang,
                             code_switched, clarify, text, reply_lang)

        # --- TTS: failure degrades to a text-only reply (re-running STT on retry would cost far more) ---
        tts_candidates = ctx.routes.get(("tts", reply_lang)) or []
        if tts_candidates:
            try:
                tts, tts_spec, tts_ms = self._chain("tts", tts_candidates, lambda sp: (
                    registry.tts_for(sp).synthesize, (text,), {"language": reply_lang}))
                decision.tts, decision.tts_model_id, decision.tts_latency_ms = tts, tts_spec.id, tts_ms
            except ProviderError as exc:
                logger.warning("pipeline.tts_degraded", extra={"fields": {"code": exc.code, "language": reply_lang}})
        else:
            logger.warning("pipeline.tts_degraded", extra={"fields": {"code": "NO_TTS_MODEL", "language": reply_lang}})
        return decision

    def _clean(self, out: SttOutput, ctx: _Ctx) -> tuple[str, list[SttSegment], str, float, float]:
        """Never trust a provider's output: enforce every invariant the database enforces, repairing what we can."""
        transcript = out.transcript.strip()[:MAX_TEXT]
        if not transcript:
            raise PermanentFailure("EMPTY_TRANSCRIPT")
        stt_conf, lang_conf = r3(out.stt_confidence), r3(out.language_confidence)
        default = self.s.default_stt_language

        def valid(seg: SttSegment) -> bool:
            return (seg.language in ctx.supported and seg.script in ("arabic", "latin") and seg.text.strip() != ""
                    and 0 <= seg.start_ms < seg.end_ms <= max(ctx.audio_ms, 1) and 0 <= seg.confidence <= 1)

        segs = out.segments
        ordered = all(a.end_ms <= b.start_ms for a, b in zip(segs, segs[1:]))
        if not segs or not ordered or not all(valid(sg) for sg in segs):
            segs = segment_by_script(transcript, total_ms=max(ctx.audio_ms, 1), confidence=stt_conf,
                                     arabic_language="ur" if "ur" in ctx.supported else default,
                                     latin_language="en" if "en" in ctx.supported else default)
        if not segs:   # e.g. digits only: no script to split on
            segs = [SttSegment(transcript, default, "latin", 0, max(ctx.audio_ms, 1), stt_conf)]
        segs = [SttSegment(sg.text, sg.language, sg.script, sg.start_ms, sg.end_ms, r3(sg.confidence)) for sg in segs]
        detected = out.detected_language if out.detected_language in ctx.supported else dominant_language(segs, default)
        return transcript, segs, detected, lang_conf, stt_conf

    # ------------------------------------------------------------------ 3. PERSIST
    def _persist(self, ctx: _Ctx, d: _Decision, worker_id: str) -> PipelineResult:
        tts_uri = tts_sha = None
        if d.tts is not None:   # idempotent content-addressed write, before the transaction
            import hashlib
            tts_sha = hashlib.sha256(d.tts.audio_wav).hexdigest()
            tts_uri = self.storage.put(audio_key(tts_sha), d.tts.audio_wav)
        with self.session_factory() as db:
            if jobs_repo.lock_mine(db, ctx.job_id, worker_id) is None:
                raise LeaseLost()
            conv = conv_repo.get(db, ctx.conversation_id, owner_id=None, for_update=True)   # serializes seq numbers
            if conv is None:
                raise PermanentFailure("CONVERSATION_NOT_FOUND")
            try:
                user_turn = conversation_service.append_turn(
                    db, conv, speaker=Speaker.USER, text=d.transcript, language_code=d.user_language,
                    is_code_switched=d.code_switched, audio_asset_id=ctx.audio_asset_id)
                stt_row = speech_repo.add_stt_result(
                    db, turn_id=user_turn.id, model_id=d.stt_model_id, transcript=d.transcript,
                    detected_language_code=d.detected_language, language_confidence=d.language_confidence,
                    stt_confidence=d.stt_confidence, latency_ms=d.stt_latency_ms)
                speech_repo.add_segments(db, stt_row.id, d.segments)
                pending = speech_repo.pending_clarification(db, conv.id)     # authoritative read, under the lock
                if pending is not None:
                    speech_repo.resolve_clarification(db, pending.id, user_turn.id)   # this utterance answers it
                tts_asset = None
                if d.tts is not None:
                    tts_asset = audio_repo.get_or_create(db, sha256=tts_sha, storage_uri=tts_uri, mime_type="audio/wav",
                                                         sample_rate_hz=d.tts.sample_rate_hz,
                                                         duration_ms=d.tts.duration_ms, size_bytes=len(d.tts.audio_wav))
                assistant_turn = conversation_service.append_turn(
                    db, conv, speaker=Speaker.ASSISTANT, text=d.assistant_text, language_code=d.assistant_language,
                    is_code_switched=False, audio_asset_id=tts_asset.id if tts_asset else None)
                if d.clarify is not None:
                    speech_repo.add_clarification(
                        db, conversation_id=conv.id, trigger_turn_id=user_turn.id, question_turn_id=assistant_turn.id,
                        stt_result_id=stt_row.id, reason=d.clarify.reason, confidence=d.clarify.confidence,
                        threshold=d.clarify.threshold)
                if tts_asset is not None:
                    speech_repo.add_tts_output(db, turn_id=assistant_turn.id, model_id=d.tts_model_id,
                                               audio_asset_id=tts_asset.id, language_code=d.assistant_language,
                                               latency_ms=d.tts_latency_ms)
                if not jobs_repo.finish_succeeded(db, ctx.job_id, worker_id, user_turn_id=user_turn.id,
                                                  assistant_turn_id=assistant_turn.id):
                    raise LeaseLost()
                db.commit()
            except AppError as exc:   # e.g. conversation ended meanwhile, turn limit: retrying cannot help
                db.rollback()
                raise PermanentFailure(exc.code) from exc
        result = PipelineResult(user_turn.id, assistant_turn.id, d.clarify.reason if d.clarify else None,
                                d.code_switched, tts_degraded=d.tts is None)
        logger.info("pipeline.completed", extra={"fields": {
            "job_id": str(ctx.job_id), "conversation_id": str(ctx.conversation_id), "user_language": d.user_language,
            "code_switched": d.code_switched, "clarification": result.clarification, "tts_degraded": result.tts_degraded,
            "stt_ms": d.stt_latency_ms, "tts_ms": d.tts_latency_ms, "stt_confidence": d.stt_confidence}})
        return result
