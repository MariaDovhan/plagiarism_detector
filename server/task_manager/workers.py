"""Top-level picklable CPU-bound worker functions for ProcessPoolExecutor."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from typing import Any

from server.bm25_gst.searcher import search_bm25_gst_matches
from server.db.session import worker_sync_session
from server.document_processing.normalizer import normalize_text_with_mapping
from server.storage.minio_client import MinIOStorage
from server.winnowing.searcher import search_winnowing_matches


def run_preprocessing_worker(original_text: str) -> dict[str, Any]:
    """Normalize text and compute offset mapping + SHA-256 checksum inside worker process."""
    normalized = normalize_text_with_mapping(original_text)
    checksum = hashlib.sha256(normalized.text.encode("utf-8")).hexdigest()
    return {
        "normalized_text": normalized.text,
        "offset_map": normalized.offset_map,
        "original_length": normalized.original_length,
        "checksum": checksum,
    }


def run_winnowing_search_worker(
    normalized_text: str,
    worker_cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Run Winnowing search inside a worker process."""
    storage = MinIOStorage.from_worker_dict(worker_cfg)
    sync_url = str(worker_cfg["sync_database_url"])
    with worker_sync_session(sync_url) as session:
        candidates = search_winnowing_matches(
            normalized_text=normalized_text,
            session=session,
            storage=storage,
            cfg=worker_cfg,
        )
    return [asdict(item) for item in candidates]


def run_bm25_gst_search_worker(
    normalized_text: str,
    worker_cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Run BM25+GST search inside a worker process."""
    storage = MinIOStorage.from_worker_dict(worker_cfg)
    sync_url = str(worker_cfg["sync_database_url"])
    with worker_sync_session(sync_url) as session:
        candidates = search_bm25_gst_matches(
            normalized_text=normalized_text,
            session=session,
            storage=storage,
            cfg=worker_cfg,
        )
    return [asdict(item) for item in candidates]
