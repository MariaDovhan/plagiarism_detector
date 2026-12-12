"""Password hashing (Argon2id), short-lived JWT access tokens, and refresh tokens."""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets
import uuid
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from server.config import get_settings

_password_hasher = PasswordHasher()


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(user_id: uuid.UUID, email: str) -> tuple[str, str, dt.datetime]:
    """Create a short-lived signed JWT access token and return (token, jti, expires_at)."""
    settings = get_settings()
    now = dt.datetime.now(dt.UTC)
    expires_at = now + dt.timedelta(minutes=settings.jwt_access_expire_minutes)
    jti = str(uuid.uuid4())
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "email": email,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, jti, expires_at


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT access token."""
    settings = get_settings()
    return jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )


def hash_refresh_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest of a raw refresh token for database storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_refresh_token() -> tuple[str, str, dt.datetime]:
    """Generate a cryptographically random refresh token and return (raw, sha256_hash, expires)."""
    settings = get_settings()
    now = dt.datetime.now(dt.UTC)
    expires_at = now + dt.timedelta(days=settings.jwt_refresh_expire_days)
    raw_token = secrets.token_urlsafe(48)
    return raw_token, hash_refresh_token(raw_token), expires_at


def generate_verification_token() -> str:
    """Generate a cryptographically random URL-safe verification token."""
    return secrets.token_urlsafe(32)
