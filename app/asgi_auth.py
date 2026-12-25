"""ASGI middleware: /mcp requires a valid bearer token (401 + WWW-Authenticate otherwise)."""
import json

from .auth import user_from_token
from .db import session_scope


class MCPAuthMiddleware:
    def __init__(self, app, prefix: str = "/mcp"):
        self.app, self.prefix = app, prefix

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith(self.prefix):
            headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
            with session_scope() as db:
                ok = user_from_token(db, headers.get("authorization")) is not None
            if not ok:
                body = json.dumps({"error": "unauthorized", "hint": "Send 'Authorization: Bearer <token>'. See README: POST /api/eval/token"}).encode()
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b'Bearer realm="twiggy"'),
                                        (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
