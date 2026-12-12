"""Resumable ELAKPI corpus synchronization and one-time indexing service."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from server.bm25_gst.stemmer import build_tsvector_text
from server.config import Settings, get_settings
from server.corpus_sync.dspace_client import (
    DSpaceRestClient,
    DSpaceUnavailableError,
    RemoteItemMetadata,
)
from server.db.models import (
    CorpusDocument,
    CorpusSyncCheckpoint,
    CorpusSyncRun,
    LexicalFingerprint,
)
from server.db.session import worker_sync_session
from server.document_processing.normalizer import normalize_text_with_mapping
from server.storage.minio_client import MinIOStorage
from server.winnowing.winnowing import compute_winnowing_fingerprints

logger = logging.getLogger(__name__)

DEFAULT_CHECKPOINT_KEY = "elakpi_full"


def _wait_for_network_recovery(
    client: DSpaceRestClient,
    stop_check: Callable[[], bool] | None,
    max_wait_sec: float = 180.0,
) -> bool:
    """
    Wait for ELAKPI network/DNS recovery during transient Wi-Fi or server outages.
    Returns True once connectivity is restored, or False if timeout/stop_check triggers.
    """
    deadline = time.monotonic() + max_wait_sec
    delay = 5.0
    logger.warning(
        "Transient network/ELAKPI outage detected; waiting up to %.0fs for recovery...",
        max_wait_sec,
    )
    while time.monotonic() < deadline:
        if stop_check is not None and stop_check():
            return False
        end_sleep = min(deadline, time.monotonic() + delay)
        while time.monotonic() < end_sleep:
            if stop_check is not None and stop_check():
                return False
            time.sleep(0.5)
        try:
            resp = client._client.get(client.base_url, timeout=8.0)
            if resp.status_code < 500:
                logger.warning("ELAKPI network connectivity restored.")
                return True
        except Exception:  # noqa: BLE001
            pass
        delay = min(delay * 1.5, 20.0)
    return False


def _metadata_checksum(item: RemoteItemMetadata) -> str:
    payload = json.dumps(
        {
            "title": item.title,
            "authors": item.authors,
            "published_date": item.published_date,
            "source_url": item.source_url,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def index_normalized_document(
    session: Session,
    storage: MinIOStorage,
    doc: CorpusDocument,
    normalized_text: str,
    checksum: str,
    settings: Settings,
) -> tuple[int, int]:
    """
    Store normalized UTF-8 text in MinIO and compute/persist Winnowing fingerprints
    and tsvector index in PostgreSQL inside the active transaction.
    """
    minio_key = f"corpus/{doc.elakpi_id}.txt"
    storage.put_text(minio_key, normalized_text)

    session.execute(delete(LexicalFingerprint).where(LexicalFingerprint.document_id == doc.id))

    _, fingerprints = compute_winnowing_fingerprints(
        normalized_text=normalized_text,
        shingle_k=settings.winnowing_shingle_k,
        window_w=settings.winnowing_window_w,
    )
    if fingerprints:
        session.add_all(
            [
                LexicalFingerprint(
                    document_id=doc.id,
                    hash_value=fp.hash_value,
                    token_pos=fp.token_pos,
                    char_start=fp.char_start,
                    char_end=fp.char_end,
                )
                for fp in fingerprints
            ]
        )

    ts_text = build_tsvector_text(normalized_text)
    doc.search_vector = func.to_tsvector("simple", ts_text) if ts_text else None
    doc.checksum = checksum
    doc.minio_text_key = minio_key
    doc.text_length = len(normalized_text)
    doc.index_status = "indexed"
    doc.last_error = None
    doc.last_synced_at = dt.datetime.now(dt.UTC)
    return len(fingerprints), 0


def _should_fast_skip(doc: CorpusDocument | None, item: RemoteItemMetadata, mode: str) -> bool:
    if mode != "incremental" or doc is None:
        return False
    if doc.index_status not in {"indexed", "no_fulltext"}:
        return False
    meta_hash = _metadata_checksum(item)
    if doc.metadata_checksum != meta_hash:
        return False
    if item.remote_last_modified is not None:
        return doc.remote_last_modified == item.remote_last_modified
    return doc.index_status == "indexed"


def _persist_fetched_item(
    session: Session,
    storage: MinIOStorage,
    item: RemoteItemMetadata,
    doc: CorpusDocument | None,
    fetched: tuple[str | None, str, str | None],
    mode: str,
    settings: Settings,
) -> tuple[str, int]:
    """Persist fetched item text and index data in PostgreSQL + MinIO."""
    raw_text, fetch_status, fetch_error = fetched
    meta_hash = _metadata_checksum(item)
    now = dt.datetime.now(dt.UTC)

    if doc is None:
        doc = CorpusDocument(
            elakpi_id=item.elakpi_id,
            title=item.title,
            authors=item.authors,
            published_date=item.published_date,
            source_url=item.source_url,
            remote_last_modified=item.remote_last_modified,
            metadata_checksum=meta_hash,
            index_status="pending",
        )
        session.add(doc)
        session.flush()
    else:
        doc.title = item.title
        doc.authors = item.authors
        doc.published_date = item.published_date
        doc.source_url = item.source_url
        doc.remote_last_modified = item.remote_last_modified

    if fetch_status == "unavailable":
        doc.index_status = "unavailable"
        doc.metadata_checksum = meta_hash
        doc.last_synced_at = now
        doc.last_error = fetch_error
        session.commit()
        return "unavailable", 0

    if fetch_status != "ok" or not raw_text:
        doc.index_status = "no_fulltext"
        doc.metadata_checksum = meta_hash
        doc.last_synced_at = now
        doc.last_error = fetch_error
        session.commit()
        return "no_fulltext", 0

    normalized = normalize_text_with_mapping(raw_text)
    if len(normalized.text) < 100:
        doc.index_status = "no_fulltext"
        doc.metadata_checksum = meta_hash
        doc.last_synced_at = now
        doc.last_error = "Нормалізований текст занадто короткий для індексації."
        session.commit()
        return "no_fulltext", 0

    content_checksum = hashlib.sha256(normalized.text.encode("utf-8")).hexdigest()
    if (
        mode == "incremental"
        and doc.index_status == "indexed"
        and doc.checksum == content_checksum
        and doc.metadata_checksum == meta_hash
    ):
        doc.last_synced_at = now
        session.commit()
        return "skipped", 0

    doc.metadata_checksum = meta_hash
    _fp_cnt, chunk_cnt = index_normalized_document(
        session=session,
        storage=storage,
        doc=doc,
        normalized_text=normalized.text,
        checksum=content_checksum,
        settings=settings,
    )
    session.commit()
    return "indexed", chunk_cnt


def _get_or_create_checkpoint(
    session: Session,
    checkpoint_key: str,
    page_size: int,
    reset: bool,
) -> CorpusSyncCheckpoint:
    cp = session.get(CorpusSyncCheckpoint, checkpoint_key)
    if cp is None:
        cp = CorpusSyncCheckpoint(
            sync_key=checkpoint_key,
            next_page=0,
            page_size=page_size,
            items_processed=0,
            items_indexed=0,
        )
        session.add(cp)
        session.commit()
        return cp

    if reset or cp.page_size != page_size:
        if reset:
            cp.next_page = 0
            cp.items_processed = 0
            cp.items_indexed = 0
        else:
            # Recalculate approximate starting page when page_size changes
            approx_offset = cp.next_page * cp.page_size
            cp.next_page = approx_offset // page_size
            cp.page_size = page_size
        cp.updated_at = dt.datetime.now(dt.UTC)
        session.commit()
    return cp


def _passes_metadata_filter(
    item: RemoteItemMetadata,
    *,
    year_from: int | None,
    year_to: int | None,
    lang: str | None,
    types: list[str] | None,
) -> bool:
    if lang and lang.lower() != "any":
        if lang.lower() not in [v.lower() for v in item.dc_langs]:
            return False
    if year_from is not None or year_to is not None:
        try:
            year = int((item.published_date or "")[:4])
        except ValueError:
            return False
        if year_from is not None and year < year_from:
            return False
        if year_to is not None and year > year_to:
            return False
    if types:
        joined = " ".join(item.dc_types).lower()
        if not any(t in joined for t in types):
            return False
    return True


def run_corpus_sync(
    mode: str = "incremental",
    limit: int | None = None,
    max_indexed: int | None = None,
    target_total_indexed: int | None = None,
    query: str | None = None,
    urls: list[str] | None = None,
    page_size: int | None = None,
    check_unavailable: bool = False,
    use_checkpoint: bool = False,
    reset_checkpoint: bool = False,
    checkpoint_key: str = DEFAULT_CHECKPOINT_KEY,
    fetch_workers: int = 4,
    year_from: int | None = None,
    year_to: int | None = None,
    lang: str | None = None,
    types: list[str] | None = None,
    stop_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    settings: Settings | None = None,
) -> dict[str, int | str]:
    """
    Synchronize local corpus from ELAKPI DSpace REST API with TEXT-bundle fast path,
    concurrent text prefetching, and optional PostgreSQL checkpoint resume.
    """
    cfg = settings or get_settings()
    eff_page_size = page_size or cfg.elakpi_page_size
    storage = MinIOStorage.from_settings(cfg)
    storage.ensure_bucket()

    with worker_sync_session(cfg.sync_database_url) as session:
        sync_run = CorpusSyncRun(mode=mode, status="running")
        session.add(sync_run)
        session.commit()
        run_id = sync_run.id

        total_db_indexed = int(
            session.execute(
                select(func.count(CorpusDocument.id)).where(
                    CorpusDocument.index_status == "indexed"
                )
            ).scalar_one()
        )

        stats: dict[str, int] = {
            "items_processed": 0,
            "items_indexed": 0,
            "items_skipped": 0,
            "items_no_fulltext": 0,
            "items_unavailable": 0,
            "items_failed": 0,
            "chunks_embedded": 0,
        }
        paused = False

        def _reached_limits() -> bool:
            if stop_check is not None and stop_check():
                return True
            if limit is not None and stats["items_processed"] >= limit:
                return True
            if max_indexed is not None and stats["items_indexed"] >= max_indexed:
                return True
            if (
                target_total_indexed is not None
                and total_db_indexed >= target_total_indexed
            ):
                return True
            return False

        try:
            with DSpaceRestClient(
                base_url=cfg.elakpi_api_base_url,
                request_delay_sec=cfg.elakpi_request_delay_sec,
                max_retries=cfg.elakpi_max_retries,
            ) as client:
                if urls:
                    explicit_items: list[RemoteItemMetadata] = []
                    for ident in urls:
                        try:
                            explicit_items.append(client.fetch_item_by_identifier(ident))
                        except Exception as exc:  # noqa: BLE001
                            stats["items_failed"] += 1
                            logger.error("Failed resolving ELAKPI identifier %s: %s", ident, exc)

                    for item in explicit_items:
                        if _reached_limits():
                            break
                        stats["items_processed"] += 1
                        existing_doc = session.execute(
                            select(CorpusDocument).where(
                                CorpusDocument.elakpi_id == item.elakpi_id
                            )
                        ).scalar_one_or_none()
                        if _should_fast_skip(existing_doc, item, mode):
                            assert existing_doc is not None
                            existing_doc.last_synced_at = dt.datetime.now(dt.UTC)
                            session.commit()
                            stats["items_skipped"] += 1
                            continue

                        fetched = client.fetch_item_fulltext(
                            item, max_size_bytes=cfg.max_file_size_bytes
                        )
                        was_indexed = existing_doc is not None and (
                            existing_doc.index_status == "indexed"
                        )
                        outcome, chunk_cnt = _persist_fetched_item(
                            session=session,
                            storage=storage,
                            item=item,
                            doc=existing_doc,
                            fetched=fetched,
                            mode=mode,
                            settings=cfg,
                        )
                        stats["chunks_embedded"] += chunk_cnt
                        key_map = {
                            "indexed": "items_indexed",
                            "skipped": "items_skipped",
                            "no_fulltext": "items_no_fulltext",
                            "unavailable": "items_unavailable",
                        }
                        stats[key_map.get(outcome, "items_failed")] += 1
                        if outcome == "indexed" and not was_indexed:
                            total_db_indexed += 1
                else:
                    track_cp = use_checkpoint and query is None
                    cp: CorpusSyncCheckpoint | None = None
                    page = 0
                    if track_cp:
                        cp = _get_or_create_checkpoint(
                            session=session,
                            checkpoint_key=checkpoint_key,
                            page_size=eff_page_size,
                            reset=reset_checkpoint,
                        )
                        page = cp.next_page

                    workers = max(1, min(8, fetch_workers))
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        while not _reached_limits():
                            try:
                                items, total_pages, total_elements = (
                                    client.fetch_items_page_with_totals(
                                        page=page,
                                        size=eff_page_size,
                                        query=query,
                                    )
                                )
                            except DSpaceUnavailableError:
                                if _wait_for_network_recovery(client, stop_check):
                                    continue
                                paused = True
                                break
                            if cp is not None:
                                cp.total_pages = total_pages
                                cp.total_elements = total_elements
                                cp.updated_at = dt.datetime.now(dt.UTC)
                                session.commit()

                            if not items:
                                break

                            # Batch-load existing DB records for the entire page in 1 SQL query
                            page_ids = [it.elakpi_id for it in items]
                            existing_rows = (
                                session.execute(
                                    select(CorpusDocument).where(
                                        CorpusDocument.elakpi_id.in_(page_ids)
                                    )
                                )
                                .scalars()
                                .all()
                            )
                            docs_by_elakpi = {d.elakpi_id: d for d in existing_rows}

                            to_fetch: list[RemoteItemMetadata] = []
                            stopped_mid_page = False
                            now_ts = dt.datetime.now(dt.UTC)

                            for item in items:
                                if _reached_limits():
                                    stopped_mid_page = True
                                    break
                                if not _passes_metadata_filter(
                                    item,
                                    year_from=year_from,
                                    year_to=year_to,
                                    lang=lang,
                                    types=types,
                                ):
                                    stats["items_skipped"] += 1
                                    continue
                                existing_doc = docs_by_elakpi.get(item.elakpi_id)
                                if _should_fast_skip(existing_doc, item, mode):
                                    assert existing_doc is not None
                                    existing_doc.last_synced_at = now_ts
                                    stats["items_processed"] += 1
                                    stats["items_skipped"] += 1
                                else:
                                    to_fetch.append(item)

                            if stats["items_skipped"] > 0:
                                session.commit()

                            # Prefetch and embed in sub-batches of 8 items for responsive stopping
                            sub_batch_size = 8
                            for start_idx in range(0, len(to_fetch), sub_batch_size):
                                if _reached_limits():
                                    stopped_mid_page = True
                                    break

                                sub_items = to_fetch[start_idx : start_idx + sub_batch_size]
                                if target_total_indexed is not None:
                                    needed = max(1, target_total_indexed - total_db_indexed)
                                    sub_items = sub_items[: min(len(sub_items), needed + 2)]
                                if max_indexed is not None:
                                    needed_run = max(1, max_indexed - stats["items_indexed"])
                                    sub_items = sub_items[: min(len(sub_items), needed_run + 2)]
                                if limit is not None:
                                    rem_limit = max(1, limit - stats["items_processed"])
                                    sub_items = sub_items[: min(len(sub_items), rem_limit)]

                                futures = [
                                    (
                                        it,
                                        pool.submit(
                                            client.fetch_item_fulltext,
                                            it,
                                            cfg.max_file_size_bytes,
                                        ),
                                    )
                                    for it in sub_items
                                ]

                                for item, fut in futures:
                                    if _reached_limits():
                                        stopped_mid_page = True
                                        break

                                    stats["items_processed"] += 1
                                    existing_doc = docs_by_elakpi.get(item.elakpi_id)
                                    was_indexed = (
                                        existing_doc is not None
                                        and existing_doc.index_status == "indexed"
                                    )

                                    try:
                                        try:
                                            fetched = fut.result()
                                        except DSpaceUnavailableError:
                                            if not _wait_for_network_recovery(client, stop_check):
                                                paused = True
                                                stopped_mid_page = True
                                                stats["items_processed"] -= 1
                                                break
                                            fetched = client.fetch_item_fulltext(
                                                item, cfg.max_file_size_bytes
                                            )

                                        outcome, chunk_cnt = _persist_fetched_item(
                                            session=session,
                                            storage=storage,
                                            item=item,
                                            doc=existing_doc,
                                            fetched=fetched,
                                            mode=mode,
                                            settings=cfg,
                                        )
                                        stats["chunks_embedded"] += chunk_cnt
                                        key_map = {
                                            "indexed": "items_indexed",
                                            "skipped": "items_skipped",
                                            "no_fulltext": "items_no_fulltext",
                                            "unavailable": "items_unavailable",
                                        }
                                        stats[key_map.get(outcome, "items_failed")] += 1
                                        if outcome == "indexed" and not was_indexed:
                                            total_db_indexed += 1
                                        logger.info(
                                            "Synced ELAKPI [page %d/%d] %s -> %s (%s)",
                                            page,
                                            total_pages,
                                            item.elakpi_id,
                                            outcome,
                                            item.title[:60],
                                        )
                                    except Exception as exc:  # noqa: BLE001
                                        session.rollback()
                                        stats["items_failed"] += 1
                                        logger.error(
                                            "Failed processing ELAKPI item %s: %s",
                                            item.elakpi_id,
                                            exc,
                                        )
                                        failed_doc = session.execute(
                                            select(CorpusDocument).where(
                                                CorpusDocument.elakpi_id == item.elakpi_id
                                            )
                                        ).scalar_one_or_none()
                                        if failed_doc is not None:
                                            failed_doc.index_status = "failed"
                                            failed_doc.last_error = str(exc)[:1000]
                                            session.commit()

                                    if progress_callback is not None:
                                        progress_callback(
                                            {
                                                "page": page,
                                                "total_pages": total_pages,
                                                "total_elements": total_elements,
                                                "total_db_indexed": total_db_indexed,
                                                **stats,
                                            }
                                        )

                            if stop_check is not None and stop_check():
                                paused = True
                                stopped_mid_page = True

                            if cp is not None:
                                # Only advance next_page when the whole page finished;
                                # otherwise keep `page` so resume fast-skips completed items on it
                                if not stopped_mid_page:
                                    cp.next_page = page + 1
                                else:
                                    cp.next_page = page
                                cp.items_processed += len(items) if not stopped_mid_page else 0
                                cp.items_indexed = total_db_indexed
                                cp.updated_at = dt.datetime.now(dt.UTC)
                                session.commit()

                            if stopped_mid_page or _reached_limits():
                                break

                            page += 1
                            if total_pages > 0 and page >= total_pages:
                                break

                if check_unavailable and not (stop_check is not None and stop_check()):
                    existing_docs = (
                        session.execute(
                            select(CorpusDocument).where(
                                CorpusDocument.index_status.in_(["indexed", "no_fulltext"])
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for existing in existing_docs:
                        try:
                            if not client.check_item_exists(existing.elakpi_id):
                                existing.index_status = "unavailable"
                                existing.last_error = (
                                    "Документ видалено або став недоступним в ELAKPI."
                                )
                                stats["items_unavailable"] += 1
                                session.commit()
                        except DSpaceUnavailableError:
                            continue

            final_status = "paused" if paused else "completed"
            run_row = session.get(CorpusSyncRun, run_id)
            if run_row is not None:
                run_row.status = final_status
                run_row.finished_at = dt.datetime.now(dt.UTC)
                for k in (
                    "items_processed",
                    "items_indexed",
                    "items_skipped",
                    "items_no_fulltext",
                    "items_unavailable",
                    "items_failed",
                ):
                    setattr(run_row, k, stats[k])
                session.commit()

            return {
                "run_id": str(run_id),
                "status": final_status,
                "total_db_indexed": total_db_indexed,
                **stats,
            }

        except Exception as exc:  # noqa: BLE001
            session.rollback()
            run_row = session.get(CorpusSyncRun, run_id)
            if run_row is not None:
                run_row.status = "failed"
                run_row.finished_at = dt.datetime.now(dt.UTC)
                run_row.last_error = str(exc)[:1000]
                for k in (
                    "items_processed",
                    "items_indexed",
                    "items_skipped",
                    "items_no_fulltext",
                    "items_unavailable",
                    "items_failed",
                ):
                    setattr(run_row, k, stats[k])
                session.commit()
            raise


def export_indexed_documents_markdown(
    output_path: Path,
    settings: Settings | None = None,
) -> int:
    """
    Export a formatted Markdown catalog of all currently indexed full-text ELAKPI
    documents from PostgreSQL into `output_path`. Returns the count of exported works.
    """
    cfg = settings or get_settings()
    with worker_sync_session(cfg.sync_database_url) as session:
        docs = (
            session.execute(
                select(CorpusDocument)
                .where(CorpusDocument.index_status == "indexed")
                .order_by(CorpusDocument.created_at.asc(), CorpusDocument.title.asc())
            )
            .scalars()
            .all()
        )

    lines: list[str] = [
        "# Перелік проіндексованих наукових робіт ELAKPI (`INDEXED_DOCUMENTS.md`)",
        "",
        f"Загальна кількість повнотекстових робіт у локальному корпусі: **{len(docs)}**",
        "",
        "| № | Назва роботи | Автори | Рік / дата | Символів | Посилання в ELAKPI |",
        "|---:|---|---|---|---:|---|",
    ]
    for idx, doc in enumerate(docs, start=1):
        safe_title = doc.title.replace("|", "\\|").replace("\n", " ").strip()
        authors_str = ", ".join(doc.authors or []) or "—"
        safe_authors = authors_str.replace("|", "\\|").replace("\n", " ").strip()
        pub_date = (doc.published_date or "—").replace("|", "\\|").strip()
        url = doc.source_url.strip()
        lines.append(
            f"| {idx} | {safe_title} | {safe_authors} | {pub_date} | "
            f"{doc.text_length:,} | [{url}]({url}) |"
        )

    lines.append("")
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return len(docs)
