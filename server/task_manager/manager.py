"""Task Manager coordinating concurrency limits, ProcessPoolExecutor, and pipeline states."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import uuid
from concurrent.futures import ProcessPoolExecutor
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from server.bm25_gst.searcher import Bm25GstMatchCandidate
from server.config import Settings
from server.db.models import PlagiarismCheck, User
from server.document_processing.normalizer import NormalizedText
from server.reporting.service import save_completed_report
from server.result_aggregation.aggregator import aggregate_results
from server.storage.minio_client import MinIOStorage, StorageUnavailableError
from server.task_manager.workers import (
    run_bm25_gst_search_worker,
    run_preprocessing_worker,
    run_winnowing_search_worker,
)
from server.task_manager.ws_hub import WebSocketHub
from server.winnowing.searcher import WinnowingMatchCandidate

logger = logging.getLogger(__name__)

STAGE_LABELS = {
    "queued": "У черзі на обробку...",
    "preprocessing": "Проводиться токенізація та обробка тексту...",
    "searching": "Виконується паралельний пошук (Winnowing та BM25+GST)...",
    "aggregating": "Агрегація та узгодження результатів...",
    "reporting": "Формування та збереження звіту...",
    "completed": "Перевірку завершено",
    "failed": "Помилка виконання перевірки",
}


class TaskManager:
    """Manages background plagiarism check pipelines, worker pool, and WS broadcasts."""

    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        storage: MinIOStorage,
        ws_hub: WebSocketHub,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.storage = storage
        self.ws_hub = ws_hub
        self.executor: ProcessPoolExecutor | None = None
        self._active_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._cancelled_checks: set[uuid.UUID] = set()

    def start(self) -> None:
        """Initialize the ProcessPoolExecutor."""
        if self.executor is None:
            self.executor = ProcessPoolExecutor(max_workers=self.settings.worker_pool_size)
            logger.info(
                "Started ProcessPoolExecutor with %d workers.", self.settings.worker_pool_size
            )

    async def shutdown(self) -> None:
        """Cancel pending asyncio wrappers and shut down ProcessPoolExecutor cleanly."""
        for task in list(self._active_tasks.values()):
            task.cancel()
        if self._active_tasks:
            await asyncio.gather(*self._active_tasks.values(), return_exceptions=True)
        self._active_tasks.clear()

        if self.executor is not None:
            self.executor.shutdown(wait=False, cancel_futures=True)
            self.executor = None
            logger.info("ProcessPoolExecutor shut down.")

    async def cancel_check(self, check_id: uuid.UUID) -> None:
        """Cancel a running or queued check pipeline prior to deletion."""
        self._cancelled_checks.add(check_id)
        task = self._active_tasks.pop(check_id, None)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def recover_interrupted_checks(self) -> None:
        """
        Handle checks left in 'queued' or 'processing' after an unexpected server restart.
        Never marks incomplete checks as completed.
        """
        async with self.session_factory() as db:
            stmt = select(PlagiarismCheck).where(
                PlagiarismCheck.status.in_(["queued", "processing"])
            )
            stuck = (await db.execute(stmt)).scalars().all()
            if not stuck:
                return

            if self.settings.startup_recovery_mode == "requeue":
                requeue_ids: list[uuid.UUID] = []
                for check in stuck:
                    if check.minio_input_key:
                        check.status = "queued"
                        check.stage = "queued"
                        check.progress = 0
                        requeue_ids.append(check.id)
                    else:
                        check.status = "failed"
                        check.stage = "failed"
                        check.error_message = (
                            "Перевірку перервано через перезапуск сервера. Запустіть повторно."
                        )
                await db.commit()
                for cid in requeue_ids:
                    self._schedule_pipeline(cid)
                logger.info("Startup recovery requeued %d checks.", len(requeue_ids))
            else:
                for check in stuck:
                    check.status = "failed"
                    check.stage = "failed"
                    check.error_message = (
                        "Перевірку перервано через перезапуск сервера. "
                        "Будь ласка, запустіть перевірку повторно."
                    )
                await db.commit()
                logger.info("Startup recovery marked %d interrupted checks as failed.", len(stuck))

    async def create_and_enqueue_check(
        self,
        db: AsyncSession,
        user: User,
        text: str,
        title: str | None = None,
    ) -> PlagiarismCheck:
        """
        Validate text and language, atomically enforce per-user active check limit (max 3),
        persist queued check, store input text in MinIO, and start background execution.
        """
        stripped = text.strip()
        if len(stripped) < self.settings.min_text_length:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Неможливо виявити плагіат: мінімальна кількість символів — "
                    f"{self.settings.min_text_length}, зараз {len(stripped)}."
                ),
            )
        if len(stripped) > self.settings.max_text_length:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Текст перевищує максимально допустиму довжину "
                    f"({self.settings.max_text_length} символів)."
                ),
            )
        if not any(ch.isalnum() for ch in stripped):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Неможливо виявити збіги: текст не містить змістовних символів.",
            )

        # Atomic concurrency check using row-level lock on user's row
        await db.execute(select(User.id).where(User.id == user.id).with_for_update())
        active_count = (
            await db.execute(
                select(func.count(PlagiarismCheck.id)).where(
                    PlagiarismCheck.user_id == user.id,
                    PlagiarismCheck.status.in_(["queued", "processing"]),
                )
            )
        ).scalar_one()

        if int(active_count) >= self.settings.max_concurrent_checks_per_user:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "concurrency_limit_exceeded",
                    "message": (
                        f"Досягнуто ліміт одночасних перевірок "
                        f"({self.settings.max_concurrent_checks_per_user}). "
                        "Дочекайтеся завершення поточних перевірок."
                    ),
                },
            )

        started_at = dt.datetime.now(dt.UTC)
        now_local = started_at.astimezone().strftime("%d.%m.%Y %H:%M")
        resolved_title = (title or "").strip() or f"Звіт {now_local}"
        check_id = uuid.uuid4()
        input_key = f"checks/{user.id}/{check_id}/input.txt"

        try:
            self.storage.put_text(input_key, stripped)
        except StorageUnavailableError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc

        check = PlagiarismCheck(
            id=check_id,
            user_id=user.id,
            title=resolved_title[:255],
            status="queued",
            stage="queued",
            progress=0,
            char_count=len(stripped),
            language_warning=None,
            minio_input_key=input_key,
            created_at=started_at,
        )
        db.add(check)
        await db.commit()
        await db.refresh(check)

        await self._emit_ws_update(check)
        self._schedule_pipeline(check.id)
        logger.info("Enqueued check_id=%s for user_id=%s", check.id, user.id)
        return check

    def _schedule_pipeline(self, check_id: uuid.UUID) -> None:
        task = asyncio.create_task(self._run_pipeline(check_id))
        self._active_tasks[check_id] = task
        task.add_done_callback(lambda _t: self._active_tasks.pop(check_id, None))

    async def _update_stage(
        self,
        check_id: uuid.UUID,
        *,
        status_val: str,
        stage: str,
        progress: int,
        error_message: str | None = None,
        minio_normalized_key: str | None = None,
    ) -> PlagiarismCheck | None:
        if check_id in self._cancelled_checks:
            return None
        async with self.session_factory() as db:
            check = (
                await db.execute(select(PlagiarismCheck).where(PlagiarismCheck.id == check_id))
            ).scalar_one_or_none()
            if check is None:
                return None
            check.status = status_val
            check.stage = stage
            check.progress = progress
            if error_message is not None:
                check.error_message = error_message
            if minio_normalized_key is not None:
                check.minio_normalized_key = minio_normalized_key
            await db.commit()
            await db.refresh(check)

        await self._emit_ws_update(check)
        return check

    async def _emit_ws_update(self, check: PlagiarismCheck) -> None:
        payload: dict[str, Any] = {
            "type": "check_update",
            "check_id": str(check.id),
            "title": check.title,
            "status": check.status,
            "stage": check.stage,
            "stage_label": STAGE_LABELS.get(check.stage, check.stage),
            "progress": check.progress,
            "error": check.error_message,
            "overall_matched_coverage_pct": check.overall_matched_coverage_pct,
            "lexical_coverage_pct": check.lexical_coverage_pct,
            "semantic_coverage_pct": check.semantic_coverage_pct,
            "created_at": check.created_at.isoformat() if check.created_at else None,
            "updated_at": check.updated_at.isoformat() if check.updated_at else None,
        }
        await self.ws_hub.broadcast_check_update(check.user_id, payload)

    async def _run_pipeline(self, check_id: uuid.UUID) -> None:
        """Run preprocessing, parallel Winnowing + BM25+GST search, aggregation, and reporting."""
        try:
            if self.executor is None:
                self.start()
            assert self.executor is not None
            loop = asyncio.get_running_loop()

            # Stage 1: Load input text & preprocess
            check = await self._update_stage(
                check_id,
                status_val="processing",
                stage="preprocessing",
                progress=10,
            )
            if check is None or not check.minio_input_key:
                return

            original_text = await asyncio.to_thread(self.storage.get_text, check.minio_input_key)
            prep_res = await loop.run_in_executor(
                self.executor,
                run_preprocessing_worker,
                original_text,
            )
            normalized_text = str(prep_res["normalized_text"])
            offset_map: list[int] = list(prep_res["offset_map"])
            original_length = int(prep_res["original_length"])
            norm_key = f"checks/{check.user_id}/{check.id}/normalized.txt"
            await asyncio.to_thread(self.storage.put_text, norm_key, normalized_text)

            # Stage 2: Parallel Winnowing + BM25+GST search in ProcessPoolExecutor
            await self._update_stage(
                check_id,
                status_val="processing",
                stage="searching",
                progress=35,
                minio_normalized_key=norm_key,
            )

            worker_cfg = self.settings.to_worker_dict()
            winnowing_future = loop.run_in_executor(
                self.executor,
                run_winnowing_search_worker,
                normalized_text,
                worker_cfg,
            )
            bm25_gst_future = loop.run_in_executor(
                self.executor,
                run_bm25_gst_search_worker,
                normalized_text,
                worker_cfg,
            )
            lex_raw, path2_raw = await asyncio.gather(winnowing_future, bm25_gst_future)

            # Stage 3: Result Aggregation
            await self._update_stage(
                check_id,
                status_val="processing",
                stage="aggregating",
                progress=80,
            )

            norm_obj = NormalizedText(
                text=normalized_text,
                offset_map=offset_map,
                original_length=original_length,
            )
            lex_candidates = [WinnowingMatchCandidate(**item) for item in lex_raw]
            path2_candidates = [Bm25GstMatchCandidate(**item) for item in path2_raw]
            aggregation = aggregate_results(
                original_text=original_text,
                normalized=norm_obj,
                lexical_candidates=lex_candidates,
                semantic_candidates=path2_candidates,
            )

            # Stage 4: Reporting & Final Persistence
            await self._update_stage(
                check_id,
                status_val="processing",
                stage="reporting",
                progress=92,
            )

            async with self.session_factory() as db:
                if check_id in self._cancelled_checks:
                    return
                db_check = (
                    await db.execute(select(PlagiarismCheck).where(PlagiarismCheck.id == check_id))
                ).scalar_one_or_none()
                if db_check is None or check_id in self._cancelled_checks:
                    return
                await save_completed_report(
                    db=db,
                    storage=self.storage,
                    check=db_check,
                    original_text=original_text,
                    aggregation=aggregation,
                )
                await self._emit_ws_update(db_check)

            logger.info("Completed check_id=%s", check_id)

        except asyncio.CancelledError:
            logger.info("Cancelled background pipeline for check_id=%s", check_id)
            raise
        except StorageUnavailableError as exc:
            if check_id not in self._cancelled_checks:
                logger.error("Storage failure during check_id=%s: %s", check_id, exc)
                await self._update_stage(
                    check_id,
                    status_val="failed",
                    stage="failed",
                    progress=0,
                    error_message=str(exc),
                )
        except Exception as exc:  # noqa: BLE001
            if check_id not in self._cancelled_checks:
                logger.exception("Unhandled error in check_id=%s: %s", check_id, exc)
                await self._update_stage(
                    check_id,
                    status_val="failed",
                    stage="failed",
                    progress=0,
                    error_message=(
                        "Сталася помилка під час пошуку збігів. "
                        "Спробуйте, будь ласка, ще раз пізніше."
                    ),
                )
        finally:
            self._cancelled_checks.discard(check_id)
