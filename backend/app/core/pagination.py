"""Opaque keyset cursors. A cursor only says 'continue after this row'; it grants no access
(ownership filters still apply to every page), so it does not need to be signed."""
import base64
import json
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.core.errors import BadRequestError


@dataclass(frozen=True)
class Cursor:
    ts: datetime   # the sort timestamp (started_at / created_at, depending on the list)
    id: UUID


def encode_cursor(ts: datetime, row_id: UUID) -> str:
    raw = json.dumps({"t": ts.isoformat(), "i": str(row_id)}).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(value: str) -> Cursor:
    try:
        data = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        ts = datetime.fromisoformat(data["t"])
        if ts.tzinfo is None:
            raise ValueError("naive timestamp")
        return Cursor(ts, UUID(data["i"]))
    except (ValueError, KeyError, TypeError) as exc:   # bad base64/JSON/uuid/shape: all caller errors
        raise BadRequestError("Invalid cursor", code="INVALID_CURSOR") from exc
