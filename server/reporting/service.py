"""Reporting service managing report persistence in PostgreSQL and MinIO."""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from server.db.models import CheckMatch, PlagiarismCheck
from server.result_aggregation.aggregator import AggregationResult
from server.storage.minio_client import (
    MinIOStorage,
    StorageObjectNotFoundError,
    StorageUnavailableError,
)

logger = logging.getLogger(__name__)


def build_report_payload(
    check: PlagiarismCheck,
    original_text: str,
    aggregation: AggregationResult,
) -> dict[str, Any]:
    """Assemble neutral, structured JSON report payload."""
    summary_message = (
        ""
        if aggregation.matches
        else "Збігів із документами локального корпусу не знайдено."
    )

    completed_at = check.completed_at or dt.datetime.now(dt.UTC)

    return {
        "check_id": str(check.id),
        "title": check.title,
        "status": "completed",
        "created_at": check.created_at.isoformat(),
        "checked_at": completed_at.isoformat(),
        "char_count": len(original_text),
        "summary_message": summary_message,
        "metrics": {
            "overall_matched_coverage_pct": aggregation.overall_matched_coverage_pct,
            "lexical_coverage_pct": aggregation.lexical_coverage_pct,
            "semantic_coverage_pct": aggregation.semantic_coverage_pct,
            "semantic_avg_similarity": aggregation.semantic_avg_similarity,
            "semantic_max_similarity": aggregation.semantic_max_similarity,
            "matched_sources_count": len(aggregation.sources),
            "lexical_matches_count": sum(
                1 for m in aggregation.matches if m.match_type == "lexical"
            ),
            "semantic_matches_count": sum(
                1 for m in aggregation.matches if m.match_type == "semantic"
            ),
        },
        "methodology": aggregation.methodology,
        "sources": [
            {
                "document_id": src.document_id,
                "title": src.title,
                "url": src.url,
                "lexical_matches_count": src.lexical_matches_count,
                "semantic_matches_count": src.semantic_matches_count,
                "max_similarity_score": src.max_similarity_score,
                "covered_chars": src.covered_chars,
            }
            for src in aggregation.sources
        ],
        "matches": [
            {
                "match_type": m.match_type,
                "match_label": m.match_label,
                "document_id": m.document_id,
                "source_title": m.source_title,
                "source_url": m.source_url,
                "user_char_start": m.user_char_start,
                "user_char_end": m.user_char_end,
                "source_char_start": m.source_char_start,
                "source_char_end": m.source_char_end,
                "similarity_score": m.similarity_score,
                "user_excerpt": m.user_excerpt,
                "source_excerpt": m.source_excerpt,
            }
            for m in aggregation.matches
        ],
        "original_text": original_text,
    }


async def save_completed_report(
    db: AsyncSession,
    storage: MinIOStorage,
    check: PlagiarismCheck,
    original_text: str,
    aggregation: AggregationResult,
) -> dict[str, Any]:
    """Persist report JSON to MinIO and check summary + matches atomically in PostgreSQL."""
    now = dt.datetime.now(dt.UTC)
    check.completed_at = now
    report_key = f"reports/{check.user_id}/{check.id}.json"
    report_payload = build_report_payload(check, original_text, aggregation)

    # Save report JSON in MinIO first; if MinIO is unavailable, fail cleanly before DB completion
    storage.put_json(report_key, report_payload)

    check.minio_report_key = report_key
    check.lexical_coverage_pct = aggregation.lexical_coverage_pct
    check.semantic_coverage_pct = aggregation.semantic_coverage_pct
    check.semantic_avg_similarity = aggregation.semantic_avg_similarity
    check.semantic_max_similarity = aggregation.semantic_max_similarity
    check.overall_matched_coverage_pct = aggregation.overall_matched_coverage_pct
    check.matched_sources_count = len(aggregation.sources)

    for m in aggregation.matches:
        doc_uuid: uuid.UUID | None = None
        try:
            doc_uuid = uuid.UUID(m.document_id)
        except ValueError:
            doc_uuid = None

        db.add(
            CheckMatch(
                check_id=check.id,
                document_id=doc_uuid,
                match_type=m.match_type,
                user_char_start=m.user_char_start,
                user_char_end=m.user_char_end,
                source_char_start=m.source_char_start,
                source_char_end=m.source_char_end,
                similarity_score=m.similarity_score,
                source_title=m.source_title,
                source_url=m.source_url,
                source_excerpt=m.source_excerpt,
                user_excerpt=m.user_excerpt,
            )
        )

    check.status = "completed"
    check.stage = "completed"
    check.progress = 100
    await db.commit()
    await db.refresh(check)
    return report_payload


async def get_owned_check(
    db: AsyncSession,
    check_id: uuid.UUID,
    user_id: uuid.UUID,
) -> PlagiarismCheck:
    """Load a check ensuring ownership by `user_id`."""
    check = (
        await db.execute(select(PlagiarismCheck).where(PlagiarismCheck.id == check_id))
    ).scalar_one_or_none()
    if check is None or check.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Перевірку або звіт не знайдено.",
        )
    return check


async def load_report_for_user(
    db: AsyncSession,
    storage: MinIOStorage,
    check_id: uuid.UUID,
    user_id: uuid.UUID,
) -> dict[str, Any]:
    """Load completed report JSON from MinIO with PostgreSQL fallback reconstruction."""
    check = await get_owned_check(db, check_id, user_id)
    if check.status != "completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Звіт ще не сформовано, оскільки перевірка не завершена.",
        )

    if check.minio_report_key:
        try:
            report = storage.get_json(check.minio_report_key)
            # Keep title synchronized in case it was renamed
            report["title"] = check.title
            return report
        except StorageObjectNotFoundError:
            logger.warning(
                "Report JSON missing in MinIO for check_id=%s; rebuilding from DB.", check.id
            )
        except StorageUnavailableError as exc:
            logger.warning("MinIO unavailable loading report check_id=%s: %s", check.id, exc)
            # Attempt DB fallback if MinIO is unreachable
            return await _rebuild_report_from_db(db, storage, check)

    return await _rebuild_report_from_db(db, storage, check)


async def _rebuild_report_from_db(
    db: AsyncSession,
    storage: MinIOStorage,
    check: PlagiarismCheck,
) -> dict[str, Any]:
    """Reconstruct report payload from PostgreSQL check_matches when MinIO object is missing."""
    matches_rows = (
        (
            await db.execute(
                select(CheckMatch)
                .where(CheckMatch.check_id == check.id)
                .order_by(CheckMatch.user_char_start.asc())
            )
        )
        .scalars()
        .all()
    )

    original_text = ""
    if check.minio_input_key:
        try:
            original_text = storage.get_text(check.minio_input_key)
        except (StorageObjectNotFoundError, StorageUnavailableError):
            original_text = "[Повний текст тимчасово недоступний у сховищі MinIO]"

    sources_by_doc: dict[str, dict[str, Any]] = {}
    matches_list: list[dict[str, Any]] = []
    for row in matches_rows:
        doc_key = str(row.document_id) if row.document_id else row.source_url
        if doc_key not in sources_by_doc:
            sources_by_doc[doc_key] = {
                "document_id": str(row.document_id or ""),
                "title": row.source_title,
                "url": row.source_url,
                "lexical_matches_count": 0,
                "semantic_matches_count": 0,
                "max_similarity_score": 0.0,
                "covered_chars": 0,
            }
        src = sources_by_doc[doc_key]
        if row.match_type == "lexical":
            src["lexical_matches_count"] += 1
        else:
            src["semantic_matches_count"] += 1
        src["max_similarity_score"] = max(src["max_similarity_score"], row.similarity_score)
        src["covered_chars"] += max(0, row.user_char_end - row.user_char_start)

        matches_list.append(
            {
                "match_type": row.match_type,
                "match_label": (
                    "Winnowing" if row.match_type == "lexical" else "BM25+GST"
                ),
                "document_id": str(row.document_id or ""),
                "source_title": row.source_title,
                "source_url": row.source_url,
                "user_char_start": row.user_char_start,
                "user_char_end": row.user_char_end,
                "source_char_start": row.source_char_start,
                "source_char_end": row.source_char_end,
                "similarity_score": row.similarity_score,
                "user_excerpt": row.user_excerpt,
                "source_excerpt": row.source_excerpt,
            }
        )

    lex_cnt = sum(1 for m in matches_list if m["match_type"] == "lexical")
    sem_cnt = sum(1 for m in matches_list if m["match_type"] == "semantic")
    summary_message = (
        "" if matches_list else "Збігів із документами локального корпусу не знайдено."
    )

    return {
        "check_id": str(check.id),
        "title": check.title,
        "status": check.status,
        "created_at": check.created_at.isoformat(),
        "checked_at": (check.completed_at or check.updated_at).isoformat(),
        "char_count": check.char_count,
        "summary_message": summary_message,
        "metrics": {
            "overall_matched_coverage_pct": check.overall_matched_coverage_pct or 0.0,
            "lexical_coverage_pct": check.lexical_coverage_pct or 0.0,
            "semantic_coverage_pct": check.semantic_coverage_pct or 0.0,
            "semantic_avg_similarity": check.semantic_avg_similarity or 0.0,
            "semantic_max_similarity": check.semantic_max_similarity or 0.0,
            "matched_sources_count": check.matched_sources_count or len(sources_by_doc),
            "lexical_matches_count": lex_cnt,
            "semantic_matches_count": sem_cnt,
        },
        "methodology": {},
        "sources": list(sources_by_doc.values()),
        "matches": matches_list,
        "original_text": original_text,
    }


async def rename_check_for_user(
    db: AsyncSession,
    storage: MinIOStorage,
    check_id: uuid.UUID,
    user_id: uuid.UUID,
    new_title: str,
) -> PlagiarismCheck:
    """Update check/report title in PostgreSQL and MinIO report JSON if present."""
    check = await get_owned_check(db, check_id, user_id)
    cleaned = new_title.strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Назва звіту не може бути порожньою.",
        )

    check.title = cleaned[:255]
    await db.commit()
    await db.refresh(check)

    if check.status == "completed" and check.minio_report_key:
        try:
            report = storage.get_json(check.minio_report_key)
            report["title"] = check.title
            storage.put_json(check.minio_report_key, report)
        except (StorageObjectNotFoundError, StorageUnavailableError) as exc:
            logger.warning("Could not update MinIO report title for check_id=%s: %s", check.id, exc)

    return check


async def delete_check_for_user(
    db: AsyncSession,
    storage: MinIOStorage,
    check_id: uuid.UUID,
    user_id: uuid.UUID,
    task_manager: Any | None = None,
) -> None:
    """Cancel if active and delete a check along with its MinIO artifacts."""
    check = await get_owned_check(db, check_id, user_id)
    if check.status in {"queued", "processing"} and task_manager is not None:
        await task_manager.cancel_check(check.id)

    minio_keys = [
        key
        for key in (check.minio_input_key, check.minio_normalized_key, check.minio_report_key)
        if key
    ]
    await db.delete(check)
    await db.commit()

    try:
        storage.delete_objects(minio_keys)
    except StorageUnavailableError as exc:
        logger.warning("MinIO cleanup warning after deleting check_id=%s: %s", check_id, exc)
