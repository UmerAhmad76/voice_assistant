"""Shared FastAPI dependencies: DB session, authentication (who?) and role checks (allowed?)."""
import logging
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.security import decode_access_token
from app.db.enums import UserRole, UserStatus
from app.db.models import User
from app.db.session import get_db
from app.repositories import users as users_repo

logger = logging.getLogger("app.auth")

DbSession = Annotated[Session, Depends(get_db)]
_bearer = HTTPBearer(auto_error=False)  # we raise our own envelope instead of FastAPI's default body


def get_current_user(db: DbSession, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> User:
    """AuthN: valid token -> load the user FRESH from the DB. Role and status come from the DB, never from
    the token, so a demoted or suspended user loses access immediately instead of at token expiry."""
    if creds is None:
        raise UnauthorizedError("Authentication required", code="AUTH_REQUIRED",
                                headers={"WWW-Authenticate": "Bearer"})
    user = users_repo.get_by_id(db, decode_access_token(creds.credentials))
    if user is None or user.status != UserStatus.ACTIVE.value:
        raise UnauthorizedError("Invalid or expired token", code="INVALID_TOKEN",
                                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'})
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: UserRole):
    """AuthZ gate. The one place role checks live (no scattered `if user.role == ...`).
    Closed by default: a role not listed is denied."""
    allowed = {r.value for r in roles}

    def checker(user: CurrentUser) -> User:
        if user.role not in allowed:
            logger.warning("auth.access_denied", extra={"fields": {"user_id": str(user.id), "role": user.role,
                                                                   "required": sorted(allowed)}})
            raise ForbiddenError("You do not have permission to perform this action")
        return user

    return checker


def enforce_auth_rate_limit(request: Request) -> None:
    """Per-IP throttle for unauthenticated auth endpoints. We use the socket address, NOT X-Forwarded-For
    (client-controlled). Behind a trusted proxy, configure the proxy-headers handling at the server level."""
    ip = request.client.host if request.client else "unknown"
    request.app.state.auth_limiter.check(ip)


# Role gates used by routers (each is an allow-list; anything not listed is denied).
StaffUser = Annotated[User, Depends(require_roles(UserRole.OPERATOR, UserRole.ADMIN))]
AdminUser = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
RaterUser = Annotated[User, Depends(require_roles(UserRole.RATER))]
RaterOrStaff = Annotated[User, Depends(require_roles(UserRole.RATER, UserRole.OPERATOR, UserRole.ADMIN))]


def get_audio_storage():
    from app.storage.local import get_storage
    return get_storage()
