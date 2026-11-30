"""SQL for the AI model registry and language->model routing."""
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import AIModel, LanguageModelRoute
from app.ml.types import ModelSpec


def to_spec(m: AIModel) -> ModelSpec:
    return ModelSpec(id=m.id, kind=m.kind, name=m.name, version=m.version, provider=m.provider, config=dict(m.config or {}))


def get(db: Session, model_id: UUID) -> AIModel | None:
    return db.get(AIModel, model_id)


def list_models(db: Session, kind: str | None, limit: int = 200) -> list[AIModel]:
    stmt = select(AIModel)
    if kind is not None:
        stmt = stmt.where(AIModel.kind == kind)
    return list(db.scalars(stmt.order_by(AIModel.kind, AIModel.name, AIModel.version).limit(limit)))


def add(db: Session, *, kind: str, name: str, version: str, provider: str, config: dict) -> AIModel:
    m = AIModel(kind=kind, name=name, version=version, provider=provider, config=config)
    db.add(m)
    db.flush()
    db.refresh(m)
    return m


def get_by_identity(db: Session, kind: str, name: str, version: str) -> AIModel | None:
    return db.scalar(select(AIModel).where(AIModel.kind == kind, AIModel.name == name, AIModel.version == version))


def upsert_route(db: Session, *, language_code: str, kind: str, priority: int, model_id: UUID) -> LanguageModelRoute:
    stmt = (insert(LanguageModelRoute).values(language_code=language_code, kind=kind, priority=priority, model_id=model_id)
            .on_conflict_do_update(index_elements=["language_code", "kind", "priority"], set_={"model_id": model_id})
            .returning(LanguageModelRoute))
    return db.scalars(stmt).one()


def list_routes(db: Session) -> list[LanguageModelRoute]:
    # Bounded by design: (#languages x 2 kinds x a few priorities).
    return list(db.scalars(select(LanguageModelRoute).order_by(
        LanguageModelRoute.language_code, LanguageModelRoute.kind, LanguageModelRoute.priority)))


def active_routes(db: Session) -> dict[tuple[str, str], list[ModelSpec]]:
    """{(kind, language): [primary, fallback, ...]} for ACTIVE models only. The table is tiny, so the pipeline
    loads it once per job instead of querying per step."""
    rows = db.execute(select(LanguageModelRoute.kind, LanguageModelRoute.language_code, AIModel)
                      .join(AIModel, AIModel.id == LanguageModelRoute.model_id)
                      .where(AIModel.status == "active")
                      .order_by(LanguageModelRoute.language_code, LanguageModelRoute.kind, LanguageModelRoute.priority)).all()
    routes: dict[tuple[str, str], list[ModelSpec]] = {}
    for kind, lang, model in rows:
        routes.setdefault((kind, lang), []).append(to_spec(model))
    return routes


def active_language_id(db: Session) -> ModelSpec | None:
    m = db.scalar(select(AIModel).where(AIModel.kind == "language_id", AIModel.status == "active")
                  .order_by(AIModel.created_at, AIModel.id).limit(1))
    return to_spec(m) if m else None
