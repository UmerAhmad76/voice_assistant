"""Authentication business rules. Every auth decision is logged with outcome + trace id (via the logger).
Services commit explicitly; any raise BEFORE a commit rolls back, so we commit first when a failure
must persist (failed-login counter, replay revocation)."""
import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError
from app.core.security import (
    DUMMY_HASH, create_access_token, hash_password, hash_refresh_token, new_refresh_token,
    password_needs_rehash, verify_password,
)
from app.db.enums import UserRole, UserStatus
from app.db.models import User
from app.repositories import refresh_tokens as tokens_repo
from app.repositories import users as users_repo

logger = logging.getLogger("app.auth")


@dataclass
class AuthResult:
    user: User
    access_token: str
    expires_in: int
    refresh_token: str      # raw value; goes ONLY into the httpOnly cookie
    refresh_max_age: int    # seconds


def _email_ref(email: str) -> str:
    """Stable short fingerprint for correlating events without putting the email into logs."""
    return hashlib.sha256(email.encode()).hexdigest()[:12]


def _invalid_credentials() -> UnauthorizedError:
    # Same message for unknown email / wrong password / locked account: no account enumeration.
    return UnauthorizedError("Invalid email or password", code="INVALID_CREDENTIALS")


def _invalid_refresh() -> UnauthorizedError:
    return UnauthorizedError("Invalid or expired session", code="INVALID_REFRESH_TOKEN")


def register(db: Session, *, email: str, password: str, display_name: str) -> User:
    """Public sign-up always creates an end_user. Privileged roles are granted only by an admin."""
    try:
        user = users_repo.add(db, email=email, password_hash=hash_password(password),
                              display_name=display_name, role=UserRole.END_USER.value)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) != "uq_users_email":
            raise  # an unexpected integrity problem is a bug, not "email taken"
        logger.info("auth.register_rejected", extra={"fields": {"reason": "email_taken", "email_ref": _email_ref(email)}})
        raise ConflictError("Email is already registered", code="EMAIL_TAKEN") from exc
    logger.info("auth.registered", extra={"fields": {"user_id": str(user.id)}})
    return user


def _issue_session(db: Session, user: User, *, family_id: UUID | None = None,
                   session_started_at: datetime | None = None, ip: str | None, user_agent: str | None) -> AuthResult:
    s = get_settings()
    now = datetime.now(UTC)
    started = session_started_at or now
    # Sliding window, but never past the absolute session cap.
    expires_at = min(now + timedelta(days=s.refresh_token_ttl_days), started + timedelta(days=s.session_absolute_days))
    if expires_at <= now:
        raise _invalid_refresh()
    raw, token_hash = new_refresh_token()
    tokens_repo.add(db, user_id=user.id, family_id=family_id or uuid4(), token_hash=token_hash,
                    session_started_at=started, expires_at=expires_at,
                    user_agent=(user_agent or "")[:255] or None, ip_address=ip)
    access, expires_in = create_access_token(user.id)
    return AuthResult(user=user, access_token=access, expires_in=expires_in, refresh_token=raw,
                      refresh_max_age=int((expires_at - now).total_seconds()))


def login(db: Session, *, email: str, password: str, ip: str | None, user_agent: str | None) -> AuthResult:
    s = get_settings()
    user = users_repo.get_by_email(db, email)
    now = datetime.now(UTC)
    locked = user is not None and user.locked_until is not None and user.locked_until > now

    if user is None or locked:
        verify_password(DUMMY_HASH, password)  # burn the same CPU time as a real check
        reason = "unknown_user" if user is None else "account_locked"
        logger.warning("auth.login_failed", extra={"fields": {"reason": reason, "email_ref": _email_ref(email), "ip": ip}})
        raise _invalid_credentials()

    if not verify_password(user.password_hash, password):
        users_repo.register_failed_login(db, user.id, max_failures=s.login_max_failures,
                                         lock_minutes=s.login_lockout_minutes)
        db.commit()  # persist the failure BEFORE raising (raise would roll back)
        logger.warning("auth.login_failed", extra={"fields": {"reason": "bad_password", "user_id": str(user.id), "ip": ip}})
        raise _invalid_credentials()

    # Only someone who knows the password learns the account is suspended.
    if user.status != UserStatus.ACTIVE.value:
        logger.warning("auth.login_denied", extra={"fields": {"reason": "suspended", "user_id": str(user.id), "ip": ip}})
        raise ForbiddenError("Account is suspended", code="ACCOUNT_SUSPENDED")

    users_repo.reset_login_state(db, user.id)
    if password_needs_rehash(user.password_hash):  # transparently upgrade hashes if argon2 params change
        user.password_hash = hash_password(password)
    result = _issue_session(db, user, ip=ip, user_agent=user_agent)
    db.commit()
    logger.info("auth.login_succeeded", extra={"fields": {"user_id": str(user.id), "ip": ip}})
    return result


def refresh(db: Session, *, raw_token: str | None, ip: str | None, user_agent: str | None) -> AuthResult:
    if not raw_token:
        raise _invalid_refresh()
    token_hash = hash_refresh_token(raw_token)
    row = tokens_repo.consume(db, token_hash)

    if row is None:
        existing = tokens_repo.get_by_hash(db, token_hash)
        if existing is not None and (existing.used_at is not None or existing.revoked_at is not None):
            # A used/revoked token came back: assume theft and kill the whole session family.
            tokens_repo.revoke_family(db, existing.family_id)
            db.commit()
            logger.warning("auth.refresh_reuse_detected",
                           extra={"fields": {"user_id": str(existing.user_id), "family_id": str(existing.family_id), "ip": ip}})
        raise _invalid_refresh()

    user = users_repo.get_by_id(db, row.user_id)
    if user is None or user.status != UserStatus.ACTIVE.value:
        tokens_repo.revoke_family(db, row.family_id)
        db.commit()
        logger.warning("auth.refresh_denied", extra={"fields": {"reason": "user_inactive", "user_id": str(row.user_id)}})
        raise _invalid_refresh()

    result = _issue_session(db, user, family_id=row.family_id, session_started_at=row.session_started_at,
                            ip=ip, user_agent=user_agent)
    db.commit()
    logger.info("auth.token_refreshed", extra={"fields": {"user_id": str(user.id)}})
    return result


def logout(db: Session, *, raw_token: str | None) -> None:
    """Idempotent. Revokes the server-side session, not just the cookie."""
    if not raw_token:
        return
    row = tokens_repo.get_by_hash(db, hash_refresh_token(raw_token))
    if row is not None:
        tokens_repo.revoke_family(db, row.family_id)
        db.commit()
        logger.info("auth.logged_out", extra={"fields": {"user_id": str(row.user_id)}})


def logout_all(db: Session, *, user: User) -> None:
    tokens_repo.revoke_all_for_user(db, user.id)
    db.commit()
    logger.info("auth.logged_out_everywhere", extra={"fields": {"user_id": str(user.id)}})


def change_role(db: Session, *, actor: User, target_id: UUID, new_role: UserRole) -> User:
    if actor.id == target_id:
        # Prevents an admin from locking the system out of its last admin by mistake.
        raise ForbiddenError("You cannot change your own role", code="CANNOT_MODIFY_SELF")
    target = users_repo.get_by_id(db, target_id)
    if target is None:
        raise NotFoundError("User not found")
    old_role = target.role
    target.role = new_role.value
    db.commit()
    logger.info("auth.role_changed", extra={"fields": {
        "actor_id": str(actor.id), "target_id": str(target.id), "old_role": old_role, "new_role": new_role.value}})
    return target
