"""SQL for the speech pipeline: STT results, language segments, TTS outputs, clarifications, history."""
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.db.enums import ClarificationStatus
from app.db.models import Clarification, LanguageSegment, SttResult, Turn, TtsOutput
from app.ml.types import SttSegment


def add_stt_result(db: Session, *, turn_id: UUID, model_id: UUID, transcript: str, detected_language_code: str,
                   language_confidence: float, stt_confidence: float, latency_ms: int) -> SttResult:
    row = SttResult(turn_id=turn_id, model_id=model_id, transcript=transcript,
                    detected_language_code=detected_language_code, language_confidence=language_confidence,
                    stt_confidence=stt_confidence, latency_ms=latency_ms, is_selected=True)
    db.add(row)
    db.flush()
    return row


def add_segments(db: Session, stt_result_id: UUID, segments: list[SttSegment]) -> None:
    db.add_all([LanguageSegment(stt_result_id=stt_result_id, seg_index=i, language_code=s.language, script=s.script,
                                text=s.text, start_ms=s.start_ms, end_ms=s.end_ms, confidence=s.confidence)
                for i, s in enumerate(segments)])
    db.flush()


def add_tts_output(db: Session, *, turn_id: UUID, model_id: UUID, audio_asset_id: UUID, language_code: str,
                   latency_ms: int) -> TtsOutput:
    row = TtsOutput(turn_id=turn_id, model_id=model_id, audio_asset_id=audio_asset_id,
                    language_code=language_code, latency_ms=latency_ms)
    db.add(row)
    db.flush()
    return row


def add_clarification(db: Session, *, conversation_id: UUID, trigger_turn_id: UUID, question_turn_id: UUID,
                      stt_result_id: UUID | None, reason: str, confidence: float, threshold: float) -> Clarification:
    row = Clarification(conversation_id=conversation_id, trigger_turn_id=trigger_turn_id,
                        question_turn_id=question_turn_id, stt_result_id=stt_result_id, reason=reason,
                        confidence=confidence, threshold=threshold)
    db.add(row)
    db.flush()
    return row


def pending_clarification(db: Session, conversation_id: UUID) -> Clarification | None:
    return db.scalar(select(Clarification).where(Clarification.conversation_id == conversation_id,
                                                 Clarification.status == ClarificationStatus.PENDING.value)
                     .order_by(Clarification.created_at.desc()).limit(1))


def resolve_clarification(db: Session, clarification_id: UUID, resolved_by_turn_id: UUID) -> None:
    db.execute(update(Clarification)
               .where(Clarification.id == clarification_id, Clarification.status == ClarificationStatus.PENDING.value)
               .values(status=ClarificationStatus.RESOLVED.value, resolved_by_turn_id=resolved_by_turn_id,
                       closed_at=func.now()))


def consecutive_clarifications(db: Session, conversation_id: UUID) -> int:
    """Clarifications asked since the assistant last gave a real (non-clarifying) answer."""
    return db.scalar(text("""
        SELECT count(*) FROM clarifications c JOIN turns q ON q.id = c.question_turn_id
        WHERE c.conversation_id = :cid AND q.seq > COALESCE((
            SELECT max(t.seq) FROM turns t
            WHERE t.conversation_id = :cid AND t.speaker = 'assistant'
              AND NOT EXISTS (SELECT 1 FROM clarifications c2 WHERE c2.question_turn_id = t.id)), 0)
    """), {"cid": conversation_id})


def recent_turns(db: Session, conversation_id: UUID, limit: int) -> list[tuple[str, str]]:
    rows = db.execute(select(Turn.speaker, Turn.text).where(Turn.conversation_id == conversation_id)
                      .order_by(Turn.seq.desc()).limit(limit)).all()
    return [(s, t) for s, t in reversed(rows)]
