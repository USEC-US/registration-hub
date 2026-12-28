"""Loopback OpenID Connect provider for full-stack Playwright browser tests."""

import json
import secrets
import time
from base64 import urlsafe_b64encode
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

CLIENT_ID = "e2e-client"
CLIENT_SECRET = "e2e-secret"
KEY_ID = "e2e-key-1"
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _pkce_s256(verifier: str) -> str:
    digest = sha256(verifier.encode("ascii")).digest()
    return urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class LoopbackOidcProvider:
    def __init__(self) -> None:
        self._lock = Lock()
        self._next = {
            "claims": {
                "sub": "e2e-default-subject",
                "email": "e2e-oidc@example.test",
                "name": "Nguyễn Văn An",
                "given_name": "Nguyễn Văn An",
                "groups": [],
            },
            "sid": "e2e-session-1",
            "cancel": False,
        }
        self._codes: dict[str, dict] = {}
        self._tokens: dict[str, dict] = {}
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._build_handler())
        self.issuer = f"http://127.0.0.1:{self._server.server_port}/application/o/hub"
        self._thread = Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def configure(
        self,
        *,
        claims: dict | None = None,
        sid: str = "e2e-session-1",
        cancel: bool = False,
    ) -> None:
        with self._lock:
            if claims is not None:
                self._next["claims"] = {
                    "sub": "e2e-default-subject",
                    "email": "e2e-oidc@example.test",
                    "name": "Nguyễn Văn An",
                    "given_name": "Nguyễn Văn An",
                    "groups": [],
                    **claims,
                }
            self._next["sid"] = sid
            self._next["cancel"] = cancel

    def sign(self, **claims) -> str:
        now = int(time.time())
        payload = {
            "iss": self.issuer,
            "aud": CLIENT_ID,
            "iat": now,
            "exp": now + 300,
            **claims,
        }
        return jwt.encode(
            payload,
            SIGNING_KEY,
            algorithm="RS256",
            headers={"kid": KEY_ID},
        )

    def logout_token(self, *, sub: str, sid: str | None = None) -> str:
        claims: dict = {
            "sub": sub,
            "jti": f"logout-{secrets.token_hex(8)}",
            "events": {"http://schemas.openid.net/event/backchannel-logout": {}},
        }
        if sid is not None:
            claims["sid"] = sid
        return self.sign(**claims)

    def _build_handler(self):
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def _send_json(self, status: int, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _redirect(self, location: str) -> None:
                self.send_response(302)
                self.send_header("Location", location)
                self.end_headers()

            def do_GET(self) -> None:
                parsed = urlsplit(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)

                if path == "/application/o/hub/.well-known/openid-configuration":
                    self._send_json(
                        200,
                        {
                            "issuer": provider.issuer,
                            "authorization_endpoint": f"{provider.issuer}/authorize/",
                            "token_endpoint": f"{provider.issuer}/token/",
                            "userinfo_endpoint": f"{provider.issuer}/userinfo/",
                            "jwks_uri": f"{provider.issuer}/jwks/",
                            "end_session_endpoint": f"{provider.issuer}/end-session/",
                            "token_endpoint_auth_methods_supported": [
                                "client_secret_post"
                            ],
                        },
                    )
                    return

                if path == "/application/o/hub/jwks/":
                    public_jwk = jwt.algorithms.RSAAlgorithm.to_jwk(
                        SIGNING_KEY.public_key(), as_dict=True
                    )
                    self._send_json(
                        200,
                        {"keys": [{**public_jwk, "kid": KEY_ID, "alg": "RS256"}]},
                    )
                    return

                if path == "/application/o/hub/authorize/":
                    redirect_uri = (query.get("redirect_uri") or [""])[0]
                    state = (query.get("state") or [""])[0]
                    challenge = (query.get("code_challenge") or [""])[0]
                    method = (query.get("code_challenge_method") or [""])[0]
                    if not redirect_uri or method != "S256" or not challenge:
                        self._send_json(400, {"error": "invalid_request"})
                        return
                    with provider._lock:
                        if provider._next["cancel"]:
                            provider._next["cancel"] = False
                            params = urlencode(
                                {"error": "access_denied", "state": state}
                            )
                            self._redirect(f"{redirect_uri}?{params}")
                            return
                        code = secrets.token_urlsafe(16)
                        provider._codes[code] = {
                            "claims": dict(provider._next["claims"]),
                            "sid": provider._next["sid"],
                            "challenge": challenge,
                        }
                    self._redirect(
                        f"{redirect_uri}?{urlencode({'code': code, 'state': state})}"
                    )
                    return

                if path == "/application/o/hub/userinfo/":
                    auth = self.headers.get("Authorization", "")
                    token = auth.removeprefix("Bearer ").strip()
                    with provider._lock:
                        claims = provider._tokens.get(token)
                    if claims is None:
                        self._send_json(401, {"error": "invalid_token"})
                        return
                    self._send_json(200, claims)
                    return

                if path == "/application/o/hub/end-session/":
                    post_logout = (query.get("post_logout_redirect_uri") or [""])[0]
                    state = (query.get("state") or [""])[0]
                    hint = (query.get("id_token_hint") or [""])[0]
                    if not post_logout or not hint:
                        self._send_json(400, {"error": "invalid_request"})
                        return
                    try:
                        jwt.decode(
                            hint,
                            SIGNING_KEY.public_key(),
                            algorithms=["RS256"],
                            audience=CLIENT_ID,
                            issuer=provider.issuer,
                        )
                    except jwt.PyJWTError:
                        self._send_json(400, {"error": "invalid_id_token_hint"})
                        return
                    suffix = f"?{urlencode({'state': state})}" if state else ""
                    self._redirect(f"{post_logout}{suffix}")
                    return

                self._send_json(404, {"error": "not_found"})

            def do_POST(self) -> None:
                parsed = urlsplit(self.path)
                if parsed.path != "/application/o/hub/token/":
                    self._send_json(404, {"error": "not_found"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                form = parse_qs(self.rfile.read(length).decode("utf-8"))
                code = (form.get("code") or [""])[0]
                verifier = (form.get("code_verifier") or [""])[0]
                client_id = (form.get("client_id") or [""])[0]
                client_secret = (form.get("client_secret") or [""])[0]
                with provider._lock:
                    entry = provider._codes.pop(code, None)
                if (
                    entry is None
                    or client_id != CLIENT_ID
                    or client_secret != CLIENT_SECRET
                    or not verifier
                    or _pkce_s256(verifier) != entry["challenge"]
                ):
                    self._send_json(400, {"error": "invalid_grant"})
                    return
                access_token = secrets.token_urlsafe(16)
                claims = entry["claims"]
                with provider._lock:
                    provider._tokens[access_token] = claims
                self._send_json(
                    200,
                    {
                        "access_token": access_token,
                        "token_type": "Bearer",
                        "id_token": provider.sign(
                            sub=claims["sub"],
                            sid=entry["sid"],
                        ),
                    },
                )

        return Handler
