import base64
import json
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization

from support.settings import DEV_PRIVATE_KEY, JWT_AUDIENCE


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def mint_token(user_id: str, ttl_seconds: int = 3600) -> str:
    private_key = serialization.load_pem_private_key(Path(DEV_PRIVATE_KEY).read_bytes(), password=None)
    now = int(time.time())
    header = _b64url(json.dumps({"alg": "EdDSA", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url(json.dumps({"sub": user_id, "aud": JWT_AUDIENCE, "iat": now, "exp": now + ttl_seconds}, separators=(",", ":")).encode())
    signature = _b64url(private_key.sign(f"{header}.{payload}".encode()))
    return f"{header}.{payload}.{signature}"
