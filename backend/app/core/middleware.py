"""Request id + security headers + access log (pure ASGI, no BaseHTTPMiddleware)."""
from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import get_settings
from app.core.logging import request_id_var

log = logging.getLogger("erp.access")
_RID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class RequestContextMiddleware:
    def __init__(self, app):
        self.app = app
        self.prod = get_settings().is_production

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        incoming = headers.get(b"x-request-id", b"").decode("latin-1")
        rid = incoming if _RID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(rid)
        path = scope.get("path", "")
        start = time.perf_counter()
        status_holder = {"status": 500}

        async def _send(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                h = list(message.get("headers") or [])
                existing = {k.lower() for k, _ in h}
                extra = [
                    (b"x-request-id", rid.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                    (b"cross-origin-opener-policy", b"same-origin"),
                ]
                if path.startswith("/api/docs"):
                    extra.append((b"content-security-policy",
                                  b"default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                                  b"style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com"))
                else:
                    extra.append((b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"))
                    if b"cache-control" not in existing:
                        extra.append((b"cache-control", b"no-store"))
                if self.prod:
                    extra.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                message["headers"] = h + [x for x in extra if x[0] not in existing]
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            log.info("%s %s %s %.1fms", scope.get("method"), path, status_holder["status"],
                     (time.perf_counter() - start) * 1000)
            request_id_var.reset(token)


class _BodyTooLarge(StarletteHTTPException):
    """Raised from receive(); FastAPI re-raises HTTPExceptions from body parsing, so it maps to 413."""

    def __init__(self, limit: int):
        super().__init__(413, f"Request body exceeds {limit} bytes")


class BodySizeLimitMiddleware:
    """Reject oversized request bodies before they are parsed/spooled (413 FILE_TOO_LARGE / BODY_TOO_LARGE).
    Checks Content-Length up front and counts streamed bytes for chunked bodies."""

    def __init__(self, app):
        self.app = app
        s = get_settings()
        self.default_limit = s.max_body_bytes
        self.upload_limit = s.import_max_bytes + 1024 * 1024   # multipart overhead

    async def _reject(self, send, limit: int, upload: bool) -> None:
        import json
        code = "FILE_TOO_LARGE" if upload else "BODY_TOO_LARGE"
        body = json.dumps({"error": {"code": code, "message": f"Request body exceeds {limit} bytes",
                                     "details": {"max_bytes": limit}}}).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                                (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        upload = scope.get("path", "").rstrip("/") == "/api/v1/imports"
        limit = self.upload_limit if upload else self.default_limit
        headers = dict(scope.get("headers") or [])
        cl = headers.get(b"content-length")
        if cl is not None:
            try:
                if int(cl) > limit:
                    return await self._reject(send, limit, upload)
            except ValueError:
                return await self._reject(send, limit, upload)
        received = 0
        started = False

        async def _receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLarge(limit)
            return message

        async def _send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, _receive, _send)
        except _BodyTooLarge:
            if not started:
                await self._reject(send, limit, upload)
