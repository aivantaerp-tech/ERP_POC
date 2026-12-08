"""Password hashing (Argon2id), JWT, opaque tokens, symmetric encryption, password policy."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import string
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings

_ph = PasswordHasher()  # argon2id with library defaults (RFC 9106 low-memory profile)
_DUMMY_HASH = _ph.hash("timing-equalizer-" + secrets.token_hex(8))


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str | None) -> bool:
    if not hashed:
        _ph_verify_dummy(pw)
        return False
    try:
        return _ph.verify(hashed, pw)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def _ph_verify_dummy(pw: str) -> None:
    try:
        _ph.verify(_DUMMY_HASH, pw)
    except Exception:
        pass


def dummy_verify(pw: str) -> None:
    """Spend the same time as a real verification (avoid user enumeration by timing)."""
    _ph_verify_dummy(pw)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_opaque_token() -> str:
    return secrets.token_urlsafe(48)


def create_access_token(user_id: str, tenant_id: str, extra: dict | None = None) -> tuple[str, int]:
    s = get_settings()
    now = datetime.now(timezone.utc)
    exp_s = s.access_token_minutes * 60
    claims = {"sub": str(user_id), "tid": str(tenant_id), "iat": now, "nbf": now,
              "exp": now + timedelta(seconds=exp_s), "iss": s.jwt_issuer, "typ": "access",
              "jti": uuid.uuid4().hex}
    if extra:
        claims.update(extra)
    return jwt.encode(claims, s.jwt_secret, algorithm="HS256"), exp_s


def decode_access_token(token: str) -> dict:
    s = get_settings()
    claims = jwt.decode(token, s.jwt_secret, algorithms=["HS256"], issuer=s.jwt_issuer,
                        options={"require": ["exp", "iat", "sub", "tid", "iss"]})
    if claims.get("typ") != "access":
        raise jwt.InvalidTokenError("wrong token type")
    return claims


# ---- symmetric encryption for *_enc columns (AES-256-GCM, nonce prepended) --------
def encrypt(plaintext: str) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(get_settings().data_key).encrypt(nonce, plaintext.encode(), b"erp")


def decrypt(blob: bytes) -> str:
    blob = bytes(blob)
    return AESGCM(get_settings().data_key).decrypt(blob[:12], blob[12:], b"erp").decode()


def sign(value: str) -> str:
    mac = hmac.new(get_settings().data_key, value.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


# ---- password policy ---------------------------------------------------------
DEFAULT_POLICY = {"min_length": 12, "require_upper": True, "require_lower": True, "require_digit": True,
                  "require_symbol": True, "history_count": 5, "max_age_days": 90,
                  "lockout_threshold": 5, "lockout_minutes": 15}


def policy_violations(pw: str, policy: dict) -> list[str]:
    errs = []
    if len(pw) < policy["min_length"]:
        errs.append(f"must be at least {policy['min_length']} characters")
    if len(pw) > 256:
        errs.append("must be at most 256 characters")
    if policy["require_upper"] and not re.search(r"[A-Z]", pw):
        errs.append("must contain an uppercase letter")
    if policy["require_lower"] and not re.search(r"[a-z]", pw):
        errs.append("must contain a lowercase letter")
    if policy["require_digit"] and not re.search(r"\d", pw):
        errs.append("must contain a digit")
    if policy["require_symbol"] and not re.search(r"[^A-Za-z0-9]", pw):
        errs.append("must contain a symbol")
    return errs


def generate_password(length: int = 16) -> str:
    """Random password that satisfies any default-shaped policy."""
    length = max(length, 16)
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*-_=+"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if not policy_violations(pw, {**DEFAULT_POLICY, "min_length": length}):
            return pw
