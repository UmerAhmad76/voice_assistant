"""Shared HTTP helpers."""
from fastapi import UploadFile
from fastapi.responses import JSONResponse

from app.core.errors import PayloadTooLargeError
from app.services.idempotency import IdempotentResult


def idempotent_response(result: IdempotentResult) -> JSONResponse:
    """Replays return the ORIGINAL status and body, flagged with a header."""
    headers = {"Idempotent-Replayed": "true"} if result.replayed else None
    return JSONResponse(status_code=result.status, content=result.body, headers=headers)


async def read_capped(upload: UploadFile, max_bytes: int) -> bytes:
    """Read an upload in chunks and stop as soon as it exceeds the limit (never buffers unbounded data)."""
    chunks, total = [], 0
    while chunk := await upload.read(64 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise PayloadTooLargeError(f"Audio is larger than {max_bytes} bytes", code="AUDIO_TOO_LARGE")
        chunks.append(chunk)
    return b"".join(chunks)
