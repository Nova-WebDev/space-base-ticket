import base64
import json
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from auth.key_loader import PublicKeyLoader
from auth.token_payload import TokenPayload
from settings import settings

EXPECTED_ALGORITHM = "EdDSA"
EXPECTED_TYPE = "JWT"


class JWTDecodeError(Exception):
    pass


class JWTDecoder:
    def __init__(self, public_key_path: str = "", audience: str = ""):
        self.public_key: Ed25519PublicKey = PublicKeyLoader.load(public_key_path or settings.public_key_path)
        self.audience = audience or settings.jwt_audience

    def decode(self, token: str) -> TokenPayload:
        header_b64, payload_b64, signature_b64 = self._split_token(token)
        self._check_header(header_b64)
        self._verify_signature(header_b64, payload_b64, signature_b64)
        payload = self._parse_json(payload_b64)
        self._check_audience(payload)
        self._check_expiry(payload)
        return TokenPayload(
            public_id=self._read_user_id(payload),
            exp=payload["exp"],
            issued_at=self._read_issued_at(payload),
        )

    @staticmethod
    def _split_token(token: str) -> tuple[str, str, str]:
        try:
            header_b64, payload_b64, signature_b64 = token.split(".")
        except ValueError:
            raise JWTDecodeError("Invalid token format")
        return header_b64, payload_b64, signature_b64

    def _check_header(self, header_b64: str) -> None:
        header = self._parse_json(header_b64)
        if header.get("alg") != EXPECTED_ALGORITHM or header.get("typ") != EXPECTED_TYPE:
            raise JWTDecodeError("Unexpected token header")

    def _verify_signature(self, header_b64: str, payload_b64: str, signature_b64: str) -> None:
        unsigned = f"{header_b64}.{payload_b64}".encode("utf-8")

        try:
            signature = self._b64decode(signature_b64)
        except ValueError as e:
            raise JWTDecodeError("Invalid signature encoding") from e

        try:
            self.public_key.verify(signature, unsigned)
        except InvalidSignature:
            raise JWTDecodeError("Invalid signature")

    def _parse_json(self, segment: str) -> dict:
        try:
            parsed = json.loads(self._b64decode(segment).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise JWTDecodeError("Invalid token segment") from e

        if not isinstance(parsed, dict):
            raise JWTDecodeError("Invalid token segment")

        return parsed

    def _check_audience(self, payload: dict) -> None:
        if payload.get("aud") != self.audience:
            raise JWTDecodeError("Unexpected audience")

    @staticmethod
    def _check_expiry(payload: dict) -> None:
        exp = payload.get("exp")
        if not isinstance(exp, int) or isinstance(exp, bool) or exp < int(time.time()):
            raise JWTDecodeError("Token expired")

    @staticmethod
    def _read_user_id(payload: dict) -> str:
        user_id = payload.get("sub")
        if not isinstance(user_id, str) or not user_id:
            raise JWTDecodeError("Missing sub")

        return user_id

    @staticmethod
    def _read_issued_at(payload: dict) -> int:
        issued_at = payload.get("iat")
        if not isinstance(issued_at, int) or isinstance(issued_at, bool):
            raise JWTDecodeError("Missing iat")

        return issued_at

    @staticmethod
    def _b64decode(data: str) -> bytes:
        padding = "=" * (-len(data) % 4)
        return base64.urlsafe_b64decode(data + padding)
