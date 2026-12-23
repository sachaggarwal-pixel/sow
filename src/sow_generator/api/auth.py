"""HTTP Basic authentication for the API.

The server stores only a salted PBKDF2 hash of the password (SOW_WEB_PASSWORD_HASH);
create one with:  sow web hash-password
"""

import base64
import binascii
import hashlib
import hmac
import secrets

from starlette.types import ASGIApp, Receive, Scope, Send

ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 600_000
PUBLIC_PATHS = frozenset({"/health"})


def hash_password(password: str, iterations: int = ITERATIONS) -> str:
    if len(password) < 12:
        raise ValueError("Use a password of at least 12 characters.")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"{ALGORITHM}${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt_b64, digest_b64 = encoded.split("$")
        if algorithm != ALGORITHM:
            return False
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(iterations))
    except (ValueError, binascii.Error):
        return False
    return hmac.compare_digest(actual, expected)


def parse_basic(header: str | None) -> tuple[str, str] | None:
    if not header or not header.lower().startswith("basic "):
        return None
    try:
        decoded = base64.b64decode(header[6:].strip(), validate=True).decode()
    except (binascii.Error, UnicodeDecodeError):
        return None
    username, sep, password = decoded.partition(":")
    return (username, password) if sep else None


class BasicAuthMiddleware:
    """Requires valid credentials on every path except PUBLIC_PATHS, including /docs.

    Successful logins put the username in scope["state"]["user"] for audit records.
    """

    def __init__(self, app: ASGIApp, username: str, password_hash: str):
        self.app = app
        self.username = username
        self.password_hash = password_hash
        self._cache: dict[str, bool] = {}  # header -> valid; PBKDF2 is deliberately slow

    def _check(self, header: str | None) -> str | None:
        creds = parse_basic(header)
        if creds is None:
            return None
        if header not in self._cache:
            user_ok = hmac.compare_digest(creds[0].encode(), self.username.encode())
            pw_ok = verify_password(creds[1], self.password_hash)
            if len(self._cache) > 32:
                self._cache.clear()
            self._cache[header] = user_ok and pw_ok
        return creds[0] if self._cache[header] else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in PUBLIC_PATHS:
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        user = self._check(headers.get("authorization"))
        if user is None:
            await send({"type": "http.response.start", "status": 401, "headers": [
                (b"www-authenticate", b'Basic realm="SOW Generator", charset="UTF-8"'),
                (b"content-type", b"application/json"),
            ]})
            await send({"type": "http.response.body", "body": b'{"detail":"Authentication required"}'})
            return
        scope.setdefault("state", {})["user"] = user
        await self.app(scope, receive, send)
