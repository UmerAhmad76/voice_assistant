"""AI model registry and language routing. Staff can read; only admins can change what production uses."""
from fastapi import APIRouter, Query, status

from app.api.deps import AdminUser, DbSession, StaffUser
from app.db.enums import ModelKind
from app.repositories import model_registry as repo
from app.schemas.models import ModelCreate, ModelOut, RouteOut, RouteSet
from app.services import models_service as service

router = APIRouter(tags=["models"])


@router.get("/models", response_model=list[ModelOut])
def list_models(db: DbSession, _user: StaffUser, kind: ModelKind | None = Query(None)) -> list[ModelOut]:
    return [service.to_out(m) for m in repo.list_models(db, kind.value if kind else None)]


@router.post("/models", response_model=ModelOut, status_code=status.HTTP_201_CREATED)
def create_model(body: ModelCreate, db: DbSession, _admin: AdminUser) -> ModelOut:
    return service.to_out(service.create_model(db, body))


@router.get("/model-routes", response_model=list[RouteOut])
def list_routes(db: DbSession, _user: StaffUser) -> list[RouteOut]:
    return [RouteOut.model_validate(r) for r in repo.list_routes(db)]


@router.put("/model-routes", response_model=RouteOut)
def set_route(body: RouteSet, db: DbSession, _admin: AdminUser) -> RouteOut:
    """Set which model serves (language, kind, priority). Idempotent: same input, same result."""
    return RouteOut.model_validate(service.set_route(db, body))
