"""Async and sync SQLAlchemy engines and session factories."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, sessionmaker

from server.config import get_settings

_async_engine: AsyncEngine | None = None
_async_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_async_engine() -> AsyncEngine:
    """Return lazily initialized async SQLAlchemy engine."""
    global _async_engine
    if _async_engine is None:
        settings = get_settings()
        _async_engine = create_async_engine(
            settings.database_url,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
        )
    return _async_engine


def get_async_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return lazily initialized async session factory."""
    global _async_session_factory
    if _async_session_factory is None:
        _async_session_factory = async_sessionmaker(
            bind=get_async_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _async_session_factory


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async database session."""
    factory = get_async_session_factory()
    async with factory() as session:
        yield session


async def dispose_async_engine() -> None:
    """Dispose the global async engine cleanly during shutdown."""
    global _async_engine, _async_session_factory
    if _async_engine is not None:
        await _async_engine.dispose()
        _async_engine = None
        _async_session_factory = None


def create_sync_session_factory(sync_database_url: str) -> sessionmaker[Session]:
    """Create a sync session factory (safe for ProcessPoolExecutor workers & CLI)."""
    engine = create_engine(
        sync_database_url,
        pool_pre_ping=True,
        pool_size=4,
        max_overflow=8,
    )
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def worker_sync_session(sync_database_url: str):
    """Context manager yielding a sync DB session and disposing its engine on exit."""
    engine = create_engine(sync_database_url, pool_pre_ping=True)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()
