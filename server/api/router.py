"""FastAPI HTTP routes for file extraction, checks, reports, corpus status, and WebSocket."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from server.api.schemas import (
    CheckDetailResponse,
    CheckSummaryResponse,
    CorpusStatusResponse,
    CreateCheckRequest,
    FileExtractResponse,
    HealthResponse,
    RenameCheckRequest,
)
from server.auth.dependencies import authenticate_websocket, get_current_user, get_verified_user
from server.config import Settings, get_settings
from server.db.models import CorpusDocument, CorpusSyncRun, PlagiarismCheck, User
from server.db.session import get_async_session_factory, get_db
from server.document_processing.extractor import (
    FileExtractionError,
    FileTooLargeError,
    extract_text_from_bytes,
)
from server.reporting.service import (
    delete_check_for_user,
    get_owned_check,
    load_report_for_user,
    rename_check_for_user,
)
from server.storage.minio_client import (
    MinIOStorage,
    StorageObjectNotFoundError,
    StorageUnavailableError,
)
from server.task_manager.manager import STAGE_LABELS, TaskManager

logger = logging.getLogger(__name__)
router = APIRouter()


def _get_task_manager(request: Request) -> TaskManager:
    return request.app.state.task_manager


def _get_storage(request: Request) -> MinIOStorage:
    return request.app.state.storage


def _to_check_summary(check: PlagiarismCheck) -> CheckSummaryResponse:
    return CheckSummaryResponse(
        check_id=str(check.id),
        title=check.title,
        status=check.status,
        stage=check.stage,
        stage_label=STAGE_LABELS.get(check.stage, check.stage),
        progress=check.progress,
        char_count=check.char_count,
        overall_matched_coverage_pct=check.overall_matched_coverage_pct,
        lexical_coverage_pct=check.lexical_coverage_pct,
        semantic_coverage_pct=check.semantic_coverage_pct,
        semantic_avg_similarity=check.semantic_avg_similarity,
        semantic_max_similarity=check.semantic_max_similarity,
        matched_sources_count=check.matched_sources_count,
        error_message=check.error_message,
        created_at=check.created_at,
        updated_at=check.updated_at,
        completed_at=check.completed_at,
    )


@router.get("/api/v1/health", response_model=HealthResponse, tags=["system"])
async def health_check(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> HealthResponse:
    """Verify PostgreSQL and MinIO availability."""
    db_status = "ok"
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Database health check failed: %s", exc)
        db_status = "unavailable"

    storage: MinIOStorage = _get_storage(request)
    minio_ok = await asyncio.to_thread(storage.health_check)
    minio_status = "ok" if minio_ok else "unavailable"
    overall = "ok" if db_status == "ok" and minio_status == "ok" else "degraded"
    return HealthResponse(status=overall, database=db_status, minio=minio_status)


@router.get("/api/v1/corpus/status", response_model=CorpusStatusResponse, tags=["corpus"])
async def corpus_status(
    _current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CorpusStatusResponse:
    """Return local ELAKPI corpus indexing summary."""
    rows = (
        await db.execute(
            select(CorpusDocument.index_status, func.count(CorpusDocument.id)).group_by(
                CorpusDocument.index_status
            )
        )
    ).all()
    counts = {str(status_name): int(cnt) for status_name, cnt in rows}
    total = sum(counts.values())

    last_run = (
        await db.execute(select(CorpusSyncRun).order_by(CorpusSyncRun.started_at.desc()).limit(1))
    ).scalar_one_or_none()

    return CorpusStatusResponse(
        total_documents=total,
        indexed_documents=counts.get("indexed", 0),
        no_fulltext_documents=counts.get("no_fulltext", 0),
        unavailable_documents=counts.get("unavailable", 0),
        failed_documents=counts.get("failed", 0),
        last_sync_at=last_run.finished_at or last_run.started_at if last_run else None,
        last_sync_status=last_run.status if last_run else None,
    )


@router.post("/api/v1/files/extract", response_model=FileExtractResponse, tags=["files"])
async def extract_file_text(
    _current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    file: Annotated[UploadFile, File(...)],
) -> FileExtractResponse:
    """Extract UTF-8 text from .txt, .docx, or .pdf (with text layer) up to 50 MB."""
    max_bytes = settings.max_file_size_bytes
    chunks: list[bytes] = []
    total_read = 0
    chunk_size = 1024 * 1024  # 1 MB increments

    try:
        while True:
            piece = await file.read(chunk_size)
            if not piece:
                break
            total_read += len(piece)
            if total_read > max_bytes:
                max_mb = max_bytes // (1024 * 1024)
                raise FileTooLargeError(
                    f"Розмір файлу перевищує максимально допустимий ліміт ({max_mb} МБ)."
                )
            chunks.append(piece)
    finally:
        await file.close()

    raw_bytes = b"".join(chunks)
    filename = file.filename or "document"

    try:
        extracted = await asyncio.to_thread(
            extract_text_from_bytes,
            raw_bytes,
            filename,
            max_bytes,
        )
    except FileExtractionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return FileExtractResponse(
        filename=filename,
        extracted_text=extracted,
        char_count=len(extracted),
    )


@router.post(
    "/api/v1/checks",
    response_model=CheckSummaryResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["checks"],
)
async def create_check(
    payload: CreateCheckRequest,
    request: Request,
    verified_user: Annotated[User, Depends(get_verified_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CheckSummaryResponse:
    """Create a background plagiarism check (requires verified email, max 3 active)."""
    task_manager = _get_task_manager(request)
    check = await task_manager.create_and_enqueue_check(
        db=db,
        user=verified_user,
        text=payload.text,
        title=payload.title,
    )
    return _to_check_summary(check)


@router.get("/api/v1/checks", response_model=list[CheckSummaryResponse], tags=["checks"])
async def list_checks(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[CheckSummaryResponse]:
    """List all checks belonging to the authenticated user (including active ones)."""
    rows = (
        (
            await db.execute(
                select(PlagiarismCheck)
                .where(PlagiarismCheck.user_id == current_user.id)
                .order_by(PlagiarismCheck.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [_to_check_summary(c) for c in rows]


@router.get("/api/v1/checks/{check_id}", response_model=CheckDetailResponse, tags=["checks"])
async def get_check_detail(
    check_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CheckDetailResponse:
    """Return status, stage, and submitted text for a single owned check."""
    check = await get_owned_check(db, check_id, current_user.id)
    storage = _get_storage(request)

    original_text: str | None = None
    if check.minio_input_key:
        try:
            original_text = await asyncio.to_thread(storage.get_text, check.minio_input_key)
        except (StorageObjectNotFoundError, StorageUnavailableError) as exc:
            logger.warning("Could not load input text for check_id=%s: %s", check.id, exc)

    summary = _to_check_summary(check)
    return CheckDetailResponse(**summary.model_dump(), original_text=original_text)


@router.get("/api/v1/checks/{check_id}/report", tags=["reports"])
async def get_check_report(
    check_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    """Return full aggregated report JSON for a completed owned check."""
    storage = _get_storage(request)
    return await load_report_for_user(db, storage, check_id, current_user.id)


@router.patch("/api/v1/checks/{check_id}", response_model=CheckSummaryResponse, tags=["reports"])
async def rename_check(
    check_id: uuid.UUID,
    payload: RenameCheckRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CheckSummaryResponse:
    """Rename a check/report title."""
    storage = _get_storage(request)
    updated = await rename_check_for_user(db, storage, check_id, current_user.id, payload.title)
    return _to_check_summary(updated)


@router.delete(
    "/api/v1/checks/{check_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["checks"],
)
async def delete_check(
    check_id: uuid.UUID,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Delete an owned check (including active checks, which are cancelled first)."""
    storage = _get_storage(request)
    task_manager = _get_task_manager(request)
    await delete_check_for_user(
        db, storage, check_id, current_user.id, task_manager=task_manager
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.websocket("/ws/checks")
async def checks_websocket(websocket: WebSocket) -> None:
    """
    Authenticated WebSocket stream delivering real-time status/stage updates
    for all active checks owned by the connected user.
    """
    session_factory = get_async_session_factory()
    async with session_factory() as db:
        user = await authenticate_websocket(websocket, db)

    if user is None:
        await websocket.close(code=4401, reason="Unauthorized")
        return

    ws_hub = websocket.app.state.ws_hub
    await websocket.accept()
    await ws_hub.connect(user.id, websocket)

    try:
        while True:
            # Keep connection open and handle optional client pings
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        await ws_hub.disconnect(user.id, websocket)
