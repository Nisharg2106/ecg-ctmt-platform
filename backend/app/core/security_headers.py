"""Pure-ASGI middleware adding defensive response headers. No framework imports (testable with a fake ASGI app).

* every response: X-Content-Type-Options, X-Frame-Options, Referrer-Policy
* API responses: Cache-Control: no-store (they carry patient-related metadata; previews already set it themselves)
* HSTS only when enabled (i.e. behind TLS in non-dev); existing headers are never overwritten.
"""
from __future__ import annotations

BASE_HEADERS = {
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"referrer-policy": b"no-referrer",
}
HSTS = (b"strict-transport-security", b"max-age=31536000; includeSubDomains")


class SecurityHeadersMiddleware:
    def __init__(self, app, *, api_prefix: str = "/api", hsts: bool = False) -> None:
        self.app, self.api_prefix, self.hsts = app, api_prefix, hsts

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_api = scope.get("path", "").startswith(self.api_prefix)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}
                extra = dict(BASE_HEADERS)
                if is_api:
                    extra[b"cache-control"] = b"no-store"
                if self.hsts:
                    extra[HSTS[0]] = HSTS[1]
                headers += [(k, v) for k, v in extra.items() if k not in present]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
