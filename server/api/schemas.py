"""Pydantic request and response schemas for checks, file extraction, and reports."""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Server health check status."""

    status: str
    database: str
    minio: str


class FileExtractResponse(BaseModel):
    """Extracted text metadata from an uploaded file."""

    filename: str
    extracted_text: str
    char_count: int


class CreateCheckRequest(BaseModel):
    """Payload to start a background plagiarism check."""

    text: str
    title: str | None = Field(default=None, max_length=255)


class RenameCheckRequest(BaseModel):
    """Payload to rename a check/report title."""

    title: str = Field(min_length=1, max_length=255)


class CheckSummaryResponse(BaseModel):
    """Summary representation of a plagiarism check for creation and history lists."""

    check_id: str
    title: str
    status: str
    stage: str
    stage_label: str
    progress: int
    char_count: int
    overall_matched_coverage_pct: float | None = None
    lexical_coverage_pct: float | None = None
    semantic_coverage_pct: float | None = None
    semantic_avg_similarity: float | None = None
    semantic_max_similarity: float | None = None
    matched_sources_count: int | None = None
    error_message: str | None = None
    created_at: dt.datetime
    updated_at: dt.datetime
    completed_at: dt.datetime | None = None


class CheckDetailResponse(CheckSummaryResponse):
    """Detailed check status including submitted original text for active monitoring."""

    original_text: str | None = None


class CorpusStatusResponse(BaseModel):
    """Local indexed corpus statistics."""

    total_documents: int
    indexed_documents: int
    no_fulltext_documents: int
    unavailable_documents: int
    failed_documents: int
    last_sync_at: dt.datetime | None = None
    last_sync_status: str | None = None
