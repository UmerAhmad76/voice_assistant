"""Liveness (is the process alive?) vs readiness (can it serve traffic?) + Prometheus metrics."""
import logging

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError, SQLAlchemyError

from app.api.deps import DbSession
from app.core.config import get_settings

logger = logging.getLogger("app.health")
router = APIRouter(tags=["ops"])


@router.get("/health/live")
def live() -> dict:
    """Trivial on purpose: if this fails the process is stuck and should be restarted."""
    return {"status": "alive", "version": get_settings().service_version}


@router.get("/health/ready")
def ready(db: DbSession) -> JSONResponse:
    """Actually exercises the database and confirms migrations were applied."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.warning("health.not_ready", extra={"fields": {"failed_check": "database"}}, exc_info=True)
        return JSONResponse(status_code=503, content={"status": "not_ready", "checks": {"database": "fail"}})
    try:
        revision = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    except ProgrammingError:  # table missing => `alembic upgrade head` was never run
        logger.warning("health.not_ready", extra={"fields": {"failed_check": "migrations"}})
        return JSONResponse(status_code=503, content={"status": "not_ready",
                                                      "checks": {"database": "ok", "migrations": "missing"}})
    return JSONResponse(content={"status": "ready", "checks": {"database": "ok", "migrations": revision}})


@router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    """Prometheus scrape endpoint. In production, expose it on the internal network only."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@router.get("/health/speech")
def speech_configuration(db: DbSession) -> dict:
    """Reports selected provider mode, not an inference or worker health test."""
    from app.repositories.model_registry import active_routes, active_language_id

    routes = active_routes(db)
    required = [routes.get((kind, lang), []) for kind in ("stt", "tts") for lang in ("en", "ur")]
    if not all(required):
        return {"mode": "unconfigured"}
    lid = active_language_id(db)
    if any(spec.provider == "fake" for group in required for spec in group) or (lid and lid.provider == "fake"):
        return {"mode": "test"}
    return {"mode": "real"}
