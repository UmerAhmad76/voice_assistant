"""Caps request body size even when the client omits/lies about Content-Length (chunked uploads). The check
raises INSIDE the app stack, so the normal error handler answers with a clean 413 JSON envelope."""
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import PayloadTooLargeError


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope["headers"]).get(b"content-length")
        too_big = PayloadTooLargeError("Request body is too large")
        if declared and declared.isdigit() and int(declared) > self.max_bytes:
            await self._reject(scope, receive, send, too_big)
            return
        received = 0

        async def counting_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # FastAPI treats generic exceptions while parsing a body as 400.
                    # HTTPException keeps the 413 contract for chunked requests.
                    raise HTTPException(status_code=413, detail=too_big.message)
            return message

        await self.app(scope, counting_receive, send)

    async def _reject(self, scope: Scope, receive: Receive, send: Send, exc: PayloadTooLargeError) -> None:
        from starlette.responses import JSONResponse
        from app.core.errors import error_body
        await JSONResponse(status_code=413, content=error_body(exc.code, exc.message))(scope, receive, send)
