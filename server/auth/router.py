"""Authentication HTTP API routes supporting short-lived JWT access and rotating refresh tokens."""

from __future__ import annotations

import datetime as dt
import html
import logging
from typing import Annotated

import jwt
from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from server.auth.dependencies import bearer_scheme, get_current_user
from server.auth.email_service import send_verification_email
from server.auth.security import (
    create_access_token,
    create_refresh_token,
    decode_access_token,
    generate_verification_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from server.db.models import RefreshToken, RevokedToken, User
from server.db.session import get_db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class UserProfile(BaseModel):
    """Public user profile returned to client."""

    id: str
    email: EmailStr
    is_verified: bool
    created_at: dt.datetime


class RegisterRequest(BaseModel):
    """Registration payload requiring email, password, and terms acceptance."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    accepted_terms: bool


class LoginRequest(BaseModel):
    """Login credentials payload."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    """Refresh token exchange payload."""

    refresh_token: str = Field(min_length=16, max_length=512)


class LogoutRequest(BaseModel):
    """Optional logout payload carrying the client's refresh token for revocation."""

    refresh_token: str | None = Field(default=None, max_length=512)


class AuthResponse(BaseModel):
    """JWT access + refresh authentication response with user profile."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserProfile
    verification_email_sent: bool = False


class VerifyEmailRequest(BaseModel):
    """Token payload for confirming email address from client UI."""

    token: str = Field(min_length=8, max_length=256)


class MessageResponse(BaseModel):
    """Simple confirmation message response."""

    message: str
    is_verified: bool | None = None


def _to_profile(user: User) -> UserProfile:
    return UserProfile(
        id=str(user.id),
        email=user.email,
        is_verified=user.is_verified,
        created_at=user.created_at,
    )


async def _issue_token_pair(db: AsyncSession, user: User) -> tuple[str, str]:
    """Create a fresh JWT access token and persist a new refresh token hash."""
    access_token, _, _ = create_access_token(user.id, user.email)
    raw_refresh, refresh_hash, refresh_expires = create_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=refresh_hash,
            expires_at=refresh_expires,
        )
    )
    await db.commit()
    return access_token, raw_refresh


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthResponse:
    """Register a new user, hash password with Argon2, send verification email, and auto-login."""
    if not payload.accepted_terms:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Необхідно погодитися з умовами використання системи.",
        )

    normalized_email = payload.email.strip().lower()
    existing = (
        await db.execute(select(User).where(User.email == normalized_email))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Користувач із такою електронною адресою вже зареєстрований.",
        )

    verification_token = generate_verification_token()
    now = dt.datetime.now(dt.UTC)
    user = User(
        email=normalized_email,
        password_hash=hash_password(payload.password),
        is_verified=False,
        verification_token=verification_token,
        verification_sent_at=now,
        accepted_terms_at=now,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    email_sent = await send_verification_email(user.email, verification_token)
    access_token, refresh_token = await _issue_token_pair(db, user)
    logger.info("Registered new user id=%s", user.id)

    return AuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user=_to_profile(user),
        verification_email_sent=email_sent,
    )


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthResponse:
    """Authenticate user with email/password and issue access + refresh tokens."""
    normalized_email = payload.email.strip().lower()
    user = (
        await db.execute(select(User).where(User.email == normalized_email))
    ).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Невірна електронна адреса або пароль.",
        )

    access_token, refresh_token = await _issue_token_pair(db, user)
    logger.info("User logged in id=%s", user.id)
    return AuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user=_to_profile(user),
        verification_email_sent=False,
    )


@router.post("/refresh", response_model=AuthResponse)
async def refresh_auth_tokens(
    payload: RefreshRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthResponse:
    """Validate and rotate a refresh token, issuing a fresh short-lived JWT access token."""
    raw_token = payload.refresh_token.strip()
    token_hash = hash_refresh_token(raw_token)
    now = dt.datetime.now(dt.UTC)

    rt_row = (
        await db.execute(
            select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
        )
    ).scalar_one_or_none()

    if rt_row is None or rt_row.revoked_at is not None or rt_row.expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Термін дії сесії вичерпано. Увійдіть повторно.",
        )

    user = (await db.execute(select(User).where(User.id == rt_row.user_id))).scalar_one_or_none()
    if user is None:
        rt_row.revoked_at = now
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Користувача не знайдено.",
        )

    # Rotate refresh token atomically
    rt_row.revoked_at = now
    access_token, _jti, _exp = create_access_token(user.id, user.email)
    new_raw_refresh, new_refresh_hash, new_refresh_expires = create_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=new_refresh_hash,
            expires_at=new_refresh_expires,
        )
    )
    await db.commit()
    logger.info("Refreshed auth session for user id=%s", user.id)

    return AuthResponse(
        access_token=access_token,
        refresh_token=new_raw_refresh,
        user=_to_profile(user),
        verification_email_sent=False,
    )


@router.post("/logout", response_model=MessageResponse)
async def logout(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: Annotated[LogoutRequest | None, Body()] = None,
) -> MessageResponse:
    """Revoke the current JWT access token and/or refresh token on explicit logout."""
    now = dt.datetime.now(dt.UTC)
    revoked_any = False

    if credentials is not None and credentials.credentials:
        try:
            jwt_payload = decode_access_token(credentials.credentials)
            jti = str(jwt_payload.get("jti") or "")
            sub = str(jwt_payload.get("sub") or "")
            exp_ts = int(jwt_payload.get("exp") or 0)
            if jti and sub and exp_ts:
                existing = (
                    await db.execute(select(RevokedToken).where(RevokedToken.jti == jti))
                ).scalar_one_or_none()
                if existing is None:
                    import uuid as _uuid

                    db.add(
                        RevokedToken(
                            jti=jti,
                            user_id=_uuid.UUID(sub),
                            expires_at=dt.datetime.fromtimestamp(exp_ts, tz=dt.UTC),
                        )
                    )
                revoked_any = True
        except (jwt.PyJWTError, ValueError):
            pass

    if payload is not None and payload.refresh_token:
        rt_hash = hash_refresh_token(payload.refresh_token.strip())
        rt_row = (
            await db.execute(select(RefreshToken).where(RefreshToken.token_hash == rt_hash))
        ).scalar_one_or_none()
        if rt_row is not None:
            if rt_row.revoked_at is None:
                rt_row.revoked_at = now
            revoked_any = True

    if not revoked_any:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Потрібна автентифікація.",
        )

    await db.commit()
    return MessageResponse(message="Вихід із системи виконано успішно.")


@router.get("/me", response_model=UserProfile)
async def get_me(current_user: Annotated[User, Depends(get_current_user)]) -> UserProfile:
    """Return current authenticated user's profile."""
    return _to_profile(current_user)


async def _verify_token_in_db(token: str, db: AsyncSession) -> User:
    """Find user by verification token and mark email verified."""
    user = (
        await db.execute(select(User).where(User.verification_token == token.strip()))
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Недійсний або вже використаний токен підтвердження.",
        )
    user.is_verified = True
    user.verification_token = None
    await db.commit()
    await db.refresh(user)
    logger.info("Verified email for user id=%s", user.id)
    return user


@router.get("/verify-email", response_class=HTMLResponse)
async def verify_email_link(
    token: Annotated[str, Query(min_length=8, max_length=256)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> HTMLResponse:
    """Verify email via clickable link opened in browser."""
    user = await _verify_token_in_db(token, db)
    safe_email = html.escape(user.email)
    body = f"""<!DOCTYPE html>
<html lang="uk">
<head><meta charset="utf-8"><title>Підтвердження електронної адреси</title></head>
<body style="font-family: Segoe UI, sans-serif; background:#F1FFF9; padding:40px; color:#1E293B;">
  <div style="max-width:520px; margin:auto; background:#FFFFFF; border:1px solid #B7E4CE;
              border-radius:16px; padding:28px;">
    <h2 style="color:#2E6F54; margin-top:0;">Електронну адресу підтверджено</h2>
    <p>Адресу <strong>{safe_email}</strong> успішно підтверджено.</p>
    <p>Поверніться до десктопного застосунку та натисніть «Оновити статус».</p>
  </div>
</body>
</html>"""
    return HTMLResponse(content=body, status_code=status.HTTP_200_OK)


@router.post("/verify-email", response_model=MessageResponse)
async def verify_email_post(
    payload: VerifyEmailRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MessageResponse:
    """Verify email via token submitted directly from the desktop client."""
    await _verify_token_in_db(payload.token, db)
    return MessageResponse(
        message="Електронну адресу успішно підтверджено.",
        is_verified=True,
    )


@router.post("/resend-verification", response_model=MessageResponse)
async def resend_verification(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MessageResponse:
    """Regenerate and resend verification email for an unverified user."""
    if current_user.is_verified:
        return MessageResponse(
            message="Електронна адреса вже підтверджена.",
            is_verified=True,
        )

    now = dt.datetime.now(dt.UTC)
    if (
        current_user.verification_sent_at is not None
        and (now - current_user.verification_sent_at).total_seconds() < 30
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Зачекайте 30 секунд перед повторним надсиланням листа.",
        )

    token = generate_verification_token()
    current_user.verification_token = token
    current_user.verification_sent_at = now
    await db.commit()

    sent = await send_verification_email(current_user.email, token)
    if sent:
        return MessageResponse(
            message="Лист підтвердження повторно надіслано на вашу електронну адресу.",
            is_verified=False,
        )
    return MessageResponse(
        message=(
            "Не вдалося надіслати лист через SMTP. "
            "Перевірте налаштування поштового сервера або логи."
        ),
        is_verified=False,
    )
