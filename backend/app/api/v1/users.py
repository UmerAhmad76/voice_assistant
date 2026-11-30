"""User endpoints: own profile (any authenticated user) and role management (admin only)."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.deps import CurrentUser, DbSession, require_roles
from app.db.enums import UserRole
from app.db.models import User
from app.schemas.auth import RoleUpdate, UserOut
from app.services import auth_service

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.patch("/{user_id}/role", response_model=UserOut)
def change_role(user_id: UUID, body: RoleUpdate, db: DbSession,
                admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))]) -> UserOut:
    # Mass-assignment safe: the body schema allows exactly one field, `role`.
    return UserOut.model_validate(auth_service.change_role(db, actor=admin, target_id=user_id, new_role=body.role))
