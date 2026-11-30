"""Run a mutation at most once per (user, Idempotency-Key). The key row and the business writes share ONE
transaction: either both commit or neither does. Error responses are not stored (they roll back), which is
fine because a retry of a failed request simply runs again."""
import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.repositories import idempotency as repo

logger = logging.getLogger("app.idempotency")
KEY_TTL_HOURS = 24


@dataclass
class IdempotentResult:
    status: int
    body: Any
    replayed: bool


def request_hash(scope: str, payload: dict) -> str:
    """Fingerprint of WHAT was asked (operation + canonical body). Same key + different fingerprint = misuse."""
    canonical = json.dumps({"scope": scope, "payload": payload}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def execute_once(db: Session, *, user_id: UUID, key: str, fingerprint: str,
                 handler: Callable[[], tuple[int, Any]]) -> IdempotentResult:
    """`handler` does the business writes WITHOUT committing and returns (status, json_body)."""
    repo.delete_expired(db, user_id, key)
    if not repo.try_insert(db, user_id=user_id, key=key, request_hash=fingerprint, ttl_hours=KEY_TTL_HOURS):
        existing = repo.get(db, user_id, key)
        if existing is None or existing.response_status is None:
            # Cannot normally happen (our INSERT waited for the owner to commit); fail safe, never double-run.
            raise ConflictError("A request with this Idempotency-Key is still being processed",
                                code="IDEMPOTENCY_IN_PROGRESS")
        if existing.request_hash != fingerprint:
            raise ConflictError("This Idempotency-Key was already used with a different request",
                                code="IDEMPOTENCY_KEY_CONFLICT")
        logger.info("idempotency.replayed", extra={"fields": {"user_id": str(user_id)}})
        return IdempotentResult(existing.response_status, existing.response_body, replayed=True)

    status, body = handler()
    repo.store_response(db, user_id=user_id, key=key, status=status, body=body)
    db.commit()   # business rows + idempotency record become visible together
    return IdempotentResult(status, body, replayed=False)
