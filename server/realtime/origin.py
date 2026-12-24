"""WebSocket Origin validation aligned with CORS_ALLOWED_ORIGINS and ALLOWED_HOSTS."""

from urllib.parse import urlparse

from django.conf import settings
from django.http.request import validate_host

ORIGIN_REJECTED = 4403


def _is_allowed_origin(origin: str) -> bool:
    try:
        parsed = urlparse(origin)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    normalized = f"{parsed.scheme}://{parsed.netloc}".lower()
    allowed_origins = {
        entry.rstrip("/").lower()
        for entry in getattr(settings, "CORS_ALLOWED_ORIGINS", ())
    }
    if normalized in allowed_origins:
        return True
    hostname = parsed.hostname
    # ALLOWED_HOSTS has no ports, so another port must be listed as a CORS origin.
    if not hostname or port is not None or "@" in parsed.netloc:
        return False
    return validate_host(hostname.lower(), settings.ALLOWED_HOSTS)


class OriginValidatorMiddleware:
    """Reject WebSocket connections whose Origin is missing or untrusted."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            origin = None
            for name, value in scope.get("headers", ()):
                if name == b"origin":
                    origin = value.decode("latin1")
                    break
            if not origin or not _is_allowed_origin(origin):
                await send({"type": "websocket.close", "code": ORIGIN_REJECTED})
                return
        return await self.app(scope, receive, send)
