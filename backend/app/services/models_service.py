"""AI model registry + language routing (admin writes, staff reads) and the demo seed."""
import logging
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.logging import redact
from app.db.models import AIModel
from app.ml.registry import known_providers
from app.repositories import languages as languages_repo
from app.repositories import model_registry as repo
from app.schemas.models import ModelCreate, ModelOut, RouteSet

logger = logging.getLogger("app.models")


def to_out(m: AIModel) -> ModelOut:
    return ModelOut(id=m.id, kind=m.kind, name=m.name, version=m.version, provider=m.provider, status=m.status,
                    config=redact(dict(m.config or {})), created_at=m.created_at)


def create_model(db: Session, data: ModelCreate) -> AIModel:
    kind = data.kind.value
    allowed = known_providers(kind)
    if data.provider not in allowed:
        raise BadRequestError("Unknown provider for this model kind", code="UNKNOWN_PROVIDER",
                              details={"allowed": sorted(allowed)})
    try:
        model = repo.add(db, kind=kind, name=data.name, version=data.version, provider=data.provider, config=data.config)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) != "uq_ai_models_kind_name_version":
            raise
        raise ConflictError("This model (kind, name, version) is already registered", code="MODEL_EXISTS") from exc
    logger.info("model.registered", extra={"fields": {"model_id": str(model.id), "kind": kind, "provider": data.provider}})
    return model


def set_route(db: Session, data: RouteSet):
    model = repo.get(db, data.model_id)
    if model is None:
        raise NotFoundError("Model not found")
    if model.kind != data.kind:
        raise BadRequestError("Model kind does not match route kind", code="MODEL_KIND_MISMATCH")
    if not languages_repo.exists(db, data.language_code):
        raise BadRequestError("Unsupported language", code="UNKNOWN_LANGUAGE")
    route = repo.upsert_route(db, language_code=data.language_code, kind=data.kind, priority=data.priority,
                              model_id=data.model_id)
    db.commit()
    logger.info("model.route_set", extra={"fields": {"language": data.language_code, "kind": data.kind,
                                                      "priority": data.priority, "model_id": str(data.model_id)}})
    return route


def seed_demo_models(db: Session) -> dict[str, UUID]:
    """Registers the offline 'fake' providers and routes Urdu + English to them. Idempotent: safe to rerun."""
    ids: dict[str, UUID] = {}
    for kind, name in (("stt", "fake-stt"), ("tts", "fake-tts"), ("language_id", "fake-langid")):
        m = repo.get_by_identity(db, kind, name, "1") or repo.add(db, kind=kind, name=name, version="1",
                                                                  provider="fake", config={})
        m.status = "active"
        ids[kind] = m.id
    for lang in ("ur", "en"):
        repo.upsert_route(db, language_code=lang, kind="stt", priority=0, model_id=ids["stt"])
        repo.upsert_route(db, language_code=lang, kind="tts", priority=0, model_id=ids["tts"])
    db.commit()
    return ids


def seed_real_models(db: Session, *, model_size: str = "small", device: str = "cpu", compute_type: str = "int8"):
    """Explicit operator opt-in. Do not silently mix canned and actual recognition."""
    from sqlalchemy import delete, select, update
    from app.db.models import LanguageModelRoute
    config = {"model_size": model_size, "device": device, "compute_type": compute_type}
    ids = {}
    for kind, name, provider, cfg in (
        ("stt", "whisper-local", "faster_whisper", config),
        ("tts", "espeak-local", "espeak_ng", {}),
    ):
        model = repo.get_by_identity(db, kind, name, "1")
        if model is None:
            model = repo.add(db, kind=kind, name=name, version="1", provider=provider, config=cfg)
        else:
            model.config = cfg
            model.status = "active"
        ids[kind] = model.id
    # Use Whisper auto language detection when no hint is supplied. A fake LID
    # would incorrectly pin Urdu for every clip.
    db.execute(update(AIModel).where(AIModel.kind == "language_id", AIModel.provider == "fake").values(status="deprecated"))
    # Remove fake fallback routes so a real STT failure never becomes a canned transcript.
    db.execute(delete(LanguageModelRoute).where(LanguageModelRoute.model_id.in_(
        select(AIModel.id).where(AIModel.provider == "fake"))))
    for lang in ("ur", "en"):
        for kind in ("stt", "tts"):
            repo.upsert_route(db, language_code=lang, kind=kind, priority=0, model_id=ids[kind])
    db.commit()
    return ids
