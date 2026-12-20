"""Auth primitives: PBKDF2 password hashing + HMAC-signed stateless tokens.

Prototype constraints (honest engineering, doc §13.5):
- Tokens are HMAC-SHA256 signed; no revocation list — disable the user instead
  (checked on every request). Upgrade path: argon2id + proper JWT lib.
- No external auth dependencies by design.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass

PBKDF2_ITERATIONS = 120_000
TOKEN_TTL_DEFAULT_H = 12.0


def new_secret_hex() -> str:
    return secrets.token_hex(32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_hex, dk_hex = stored.split("$")
        if algo != "pbkdf2":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), dk_hex)
    except Exception:
        return False


@dataclass
class TokenPayload:
    sub: str
    role: str
    exp: int


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64url_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def create_token(secret: bytes, sub: str, role: str, ttl_hours: float = TOKEN_TTL_DEFAULT_H) -> str:
    header = {"alg": "HS256", "typ": "facelab-token"}
    payload = {"sub": sub, "role": role, "exp": int(time.time() + ttl_hours * 3600),
               "jti": secrets.token_hex(8)}
    body = _b64url(json.dumps(header).encode()) + "." + _b64url(json.dumps(payload).encode())
    sig = hmac.new(secret, body.encode(), hashlib.sha256).digest()
    return body + "." + _b64url(sig)


def decode_token(secret: bytes, token: str) -> TokenPayload | None:
    try:
        body, sig = token.rsplit(".", 1)
        expect = hmac.new(secret, body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64url_dec(sig), expect):
            return None
        _, payload_s = body.split(".", 1)
        payload = json.loads(_b64url_dec(payload_s))
        if int(payload.get("exp", 0)) < time.time():
            return None
        return TokenPayload(sub=payload["sub"], role=payload.get("role", "viewer"),
                            exp=int(payload["exp"]))
    except Exception:
        return None
