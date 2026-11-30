"""Crypto primitives: argon2id passwords, signed access tokens, opaque refresh tokens.
We use vetted libraries only (argon2-cffi, PyJWT); nothing is hand-rolled."""
import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import get_settings
from app.core.errors import UnauthorizedError

_hasher = PasswordHasher()  # argon2id with library defaults
# Verified against when the email is unknown, so "no such user" costs the same time as "wrong password".
DUMMY_HASH = _hasher.hash("timing-equalizer-not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):  # mismatch or corrupt hash: both mean "no"
        return False


def password_needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def create_access_token(user_id: UUID, *, expires_delta: timedelta | None = None) -> tuple[str, int]:
    """Returns (jwt, expires_in_seconds). Deliberately NO role claim: roles are read from the DB per request."""
    s = get_settings()
    now = datetime.now(UTC)
    ttl = expires_delta if expires_delta is not None else timedelta(minutes=s.access_token_ttl_minutes)
    payload = {
        "sub": str(user_id), "iat": now, "exp": now + ttl,
        "iss": s.jwt_issuer, "aud": s.jwt_audience, "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256"), int(ttl.total_seconds())


def decode_access_token(token: str) -> UUID:
    """Validates signature, exp, iss and aud every time. Algorithm is pinned (no 'none'/alg-confusion)."""
    s = get_settings()
    try:
        claims = jwt.decode(
            token, s.jwt_secret, algorithms=["HS256"], audience=s.jwt_audience, issuer=s.jwt_issuer,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
        return UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise UnauthorizedError(
            "Invalid or expired token", code="INVALID_TOKEN",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        ) from exc


def new_refresh_token() -> tuple[str, str]:
    """Returns (raw_token_for_cookie, sha256_hex_for_db). The DB never sees the raw value."""
    raw = secrets.token_urlsafe(48)
    return raw, hash_refresh_token(raw)


def hash_refresh_token(raw: str) -> str:
    # Plain SHA-256 is right here: the token is 384 bits of randomness, so there is nothing to brute-force.
    return hashlib.sha256(raw.encode()).hexdigest()
