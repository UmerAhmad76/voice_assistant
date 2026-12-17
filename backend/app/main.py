"""Application factory: wires config, logging, middleware, error handlers and routers."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.v1.router import api_v1_router
from app.core.config import get_settings
from app.core.body_limit import BodySizeLimitMiddleware
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import ObservabilityMiddleware
from app.core.rate_limit import SlidingWindowLimiter
from app.core.security_headers import SecurityHeadersMiddleware
from app.db.session import get_engine

logger = logging.getLogger("app")


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        logger.info("app.started", extra={"fields": {"env": settings.app_env}})
        yield
        if get_engine.cache_info().currsize:   # only dispose if an engine was ever created
            get_engine().dispose()
        logger.info("app.stopped")

    is_prod = settings.app_env == "production"
    app = FastAPI(
        title="Multilingual Voice Assistant API",
        version=settings.service_version,
        lifespan=lifespan,
        docs_url=None if is_prod else "/docs",       # no interactive docs in production
        redoc_url=None,
        openapi_url=None if is_prod else "/openapi.json",
    )
    app.state.auth_limiter = SlidingWindowLimiter(settings.auth_rate_limit_per_minute, 60)
    app.state.upload_limiter = SlidingWindowLimiter(settings.upload_rate_limit_per_minute, 60)

    # Added innermost -> outermost. CORS is outermost so preflights are answered first.
    # Body cap = largest allowed audio + room for multipart framing. The audio limit itself is enforced exactly later.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.audio_max_bytes + 1_000_000)
    app.add_middleware(SecurityHeadersMiddleware, production=is_prod)
    app.add_middleware(ObservabilityMiddleware)
    if settings.cors_origins:  # empty allowlist => no cross-origin access at all (closed by default)
        app.add_middleware(
            CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
            expose_headers=["X-Trace-Id"],
        )
    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(api_v1_router, prefix="/api/v1")
    return app


app = create_app()
