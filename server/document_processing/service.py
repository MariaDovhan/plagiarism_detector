"""Document processing service coordinating normalization and storage."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from server.document_processing.normalizer import NormalizedText, normalize_text_with_mapping
from server.storage.minio_client import MinIOStorage


@dataclass(slots=True)
class ProcessedDocument:
    """Normalized document data and checksums ready for indexing or checking."""

    normalized: NormalizedText
    checksum: str


def process_text(text: str) -> ProcessedDocument:
    """Normalize text with character offset mapping and compute SHA-256 checksum."""
    normalized = normalize_text_with_mapping(text)
    checksum = hashlib.sha256(normalized.text.encode("utf-8")).hexdigest()
    return ProcessedDocument(
        normalized=normalized,
        checksum=checksum,
    )


def save_check_texts_to_minio(
    storage: MinIOStorage,
    user_id: str,
    check_id: str,
    original_text: str,
    normalized_text: str,
) -> tuple[str, str]:
    """Store original user text and normalized text as UTF-8 objects in MinIO."""
    input_key = f"checks/{user_id}/{check_id}/input.txt"
    norm_key = f"checks/{user_id}/{check_id}/normalized.txt"
    storage.put_text(input_key, original_text)
    storage.put_text(norm_key, normalized_text)
    return input_key, norm_key
