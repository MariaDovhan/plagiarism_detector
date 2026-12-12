"""FastAPI application entrypoint, lifespan management, and TLS uvicorn runner."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from server.api.router import router as api_router
from server.auth.router import router as auth_router
from server.config import get_settings
from server.db.session import dispose_async_engine, get_async_session_factory
from server.logging_config import configure_logging
from server.storage.minio_client import MinIOStorage, StorageUnavailableError
from server.task_manager.manager import TaskManager
from server.task_manager.ws_hub import WebSocketHub

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize MinIO, ProcessPoolExecutor, WebSocket hub, and recover interrupted tasks."""
    settings = get_settings()
    configure_logging(settings.log_level)

    storage = MinIOStorage.from_settings(settings)
    ws_hub = WebSocketHub()
    session_factory = get_async_session_factory()

    task_manager = TaskManager(
        settings=settings,
        session_factory=session_factory,
        storage=storage,
        ws_hub=ws_hub,
    )
    task_manager.start()

    try:
        storage.ensure_bucket()
    except StorageUnavailableError as exc:
        logger.warning("MinIO not ready at startup: %s", exc)

    try:
        await task_manager.recover_interrupted_checks()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Startup recovery warning: %s", exc)

    app.state.storage = storage
    app.state.ws_hub = ws_hub
    app.state.task_manager = task_manager

    yield

    await task_manager.shutdown()
    await dispose_async_engine()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="Academic Plagiarism Detector API",
        version="0.2.0",
        lifespan=lifespan,
    )

    @app.exception_handler(StorageUnavailableError)
    async def storage_unavailable_handler(_req: Request, exc: StorageUnavailableError):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(exc)},
        )

    @app.exception_handler(SQLAlchemyError)
    async def db_error_handler(_req: Request, exc: SQLAlchemyError):
        logger.error("Database error: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "Помилка бази даних PostgreSQL. Спробуйте пізніше."},
        )

    app.include_router(auth_router)
    app.include_router(api_router)
    return app


app = create_app()


def run() -> None:
    """CLI entrypoint for `poetry run run-server`."""
    settings = get_settings()
    configure_logging(settings.log_level)

    uvicorn_kwargs: dict[str, object] = {
        "app": "server.main:app",
        "host": settings.server_host,
        "port": settings.server_port,
        "reload": False,
        "log_level": settings.log_level.lower(),
    }

    if settings.tls_enabled:
        cert_path = settings.resolve_path(settings.ssl_certfile)
        key_path = settings.resolve_path(settings.ssl_keyfile)
        if not cert_path.exists() or not key_path.exists():
            raise FileNotFoundError(
                f"TLS certificates not found ({cert_path}, {key_path}). "
                "Run `poetry run generate-certs` or set TLS_ENABLED=false."
            )
        uvicorn_kwargs["ssl_certfile"] = str(cert_path)
        uvicorn_kwargs["ssl_keyfile"] = str(key_path)

    uvicorn.run(**uvicorn_kwargs)


if __name__ == "__main__":
    run()
