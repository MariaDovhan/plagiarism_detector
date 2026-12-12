"""FastAPI and WebSocket authentication dependencies."""

from __future__ import annotations

import uuid
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, WebSocket, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from server.auth.security import decode_access_token
from server.db.models import RevokedToken, User
from server.db.session import get_db

bearer_scheme = HTTPBearer(auto_error=False)


async def _load_user_from_token(token: str, db: AsyncSession) -> tuple[User, dict]:
    """Validate JWT, verify it is not revoked, and return the User record."""
    try:
        payload = decode_access_token(token)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Термін дії сесії вичерпано. Увійдіть повторно.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недійсний токен автентифікації.",
        ) from exc

    jti = payload.get("jti")
    sub = payload.get("sub")
    if not jti or not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недійсний формат токена автентифікації.",
        )

    revoked_stmt = select(RevokedToken.id).where(RevokedToken.jti == str(jti))
    if (await db.execute(revoked_stmt)).scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сесію завершено. Увійдіть у систему знову.",
        )

    try:
        user_id = uuid.UUID(str(sub))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недійсний ідентифікатор користувача в токені.",
        ) from exc

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Користувача не знайдено.",
        )
    return user, payload


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Return authenticated User from Authorization: Bearer <token>."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Потрібна автентифікація.",
        )
    user, _ = await _load_user_from_token(credentials.credentials, db)
    return user


async def get_current_user_and_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> tuple[User, dict]:
    """Return authenticated User and decoded JWT payload (used for logout)."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Потрібна автентифікація.",
        )
    return await _load_user_from_token(credentials.credentials, db)


async def get_verified_user(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Ensure the authenticated user has verified their email address before starting checks."""
    if not current_user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "email_not_verified",
                "message": (
                    "Підтвердьте електронну адресу перед запуском перевірки. "
                    "Перевірте пошту або скористайтеся кнопкою повторного надсилання."
                ),
            },
        )
    return current_user


async def authenticate_websocket(websocket: WebSocket, db: AsyncSession) -> User | None:
    """Authenticate a WebSocket connection using query token or Authorization header."""
    token = websocket.query_params.get("token")
    if not token:
        auth_header = websocket.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()

    if not token:
        return None

    try:
        user, _ = await _load_user_from_token(token, db)
        return user
    except HTTPException:
        return None
