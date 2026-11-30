"""Boring-but-required response headers on every response."""
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, production: bool) -> None:
        self.app, self.production = app, production

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h["X-Content-Type-Options"] = "nosniff"
                h["Referrer-Policy"] = "strict-origin-when-cross-origin"
                if path.startswith("/api/v1/auth"):
                    h["Cache-Control"] = "no-store"   # token responses must never be cached
                if self.production:
                    h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
                    h["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"  # pure JSON API
            await send(message)

        await self.app(scope, receive, send_with_headers)
