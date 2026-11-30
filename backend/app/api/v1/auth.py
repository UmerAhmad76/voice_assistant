"""Auth endpoints. Refresh token travels only in an httpOnly cookie scoped to this router's path."""
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response, status

from app.api.deps import CurrentUser, DbSession, enforce_auth_rate_limit
from app.core.config import get_settings
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.services import auth_service
from app.services.auth_service import AuthResult

router = APIRouter(prefix="/auth", tags=["auth"])

COOKIE_NAME = "refresh_token"
COOKIE_PATH = "/api/v1/auth"  # the browser sends the cookie ONLY to these endpoints


def _client(request: Request) -> tuple[str | None, str | None]:
    return (request.client.host if request.client else None), request.headers.get("user-agent")


def _set_refresh_cookie(response: Response, result: AuthResult) -> None:
    s = get_settings()
    response.set_cookie(COOKIE_NAME, result.refresh_token, max_age=result.refresh_max_age, path=COOKIE_PATH,
                        httponly=True, secure=s.refresh_cookie_secure, samesite=s.cookie_samesite)


def _token_response(result: AuthResult) -> TokenResponse:
    return TokenResponse(access_token=result.access_token, expires_in=result.expires_in,
                         user=UserOut.model_validate(result.user))


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(enforce_auth_rate_limit)])
def register(body: RegisterRequest, db: DbSession) -> UserOut:
    user = auth_service.register(db, email=body.email, password=body.password, display_name=body.display_name)
    return UserOut.model_validate(user)


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(enforce_auth_rate_limit)])
def login(body: LoginRequest, request: Request, response: Response, db: DbSession) -> TokenResponse:
    ip, ua = _client(request)
    result = auth_service.login(db, email=body.email, password=body.password, ip=ip, user_agent=ua)
    _set_refresh_cookie(response, result)
    return _token_response(result)


@router.post("/refresh", response_model=TokenResponse, dependencies=[Depends(enforce_auth_rate_limit)])
def refresh(request: Request, response: Response, db: DbSession,
            refresh_token: Annotated[str | None, Cookie()] = None) -> TokenResponse:
    ip, ua = _client(request)
    result = auth_service.refresh(db, raw_token=refresh_token, ip=ip, user_agent=ua)
    _set_refresh_cookie(response, result)  # rotation: a NEW refresh token every time
    return _token_response(result)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response, db: DbSession, refresh_token: Annotated[str | None, Cookie()] = None) -> Response:
    auth_service.logout(db, raw_token=refresh_token)
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
def logout_all(response: Response, db: DbSession, user: CurrentUser) -> Response:
    auth_service.logout_all(db, user=user)
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
