"""SQLAlchemy ORM models for users, corpus documents, fingerprints, vectors, and checks."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from server.db.base import Base


class User(Base):
    """Registered user account with Argon2 password hash and verification status."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verification_token: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    verification_sent_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    accepted_terms_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    checks: Mapped[list[PlagiarismCheck]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class RevokedToken(Base):
    """Revoked JWT token JTIs for explicit logout invalidation."""

    __tablename__ = "revoked_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    jti: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    revoked_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RefreshToken(Base):
    """Hashed long-lived refresh tokens supporting rotation and explicit revocation."""

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CorpusDocument(Base):
    """Academic work synchronized from ELAKPI and indexed for search."""

    __tablename__ = "corpus_documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    elakpi_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    authors: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    published_date: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    remote_last_modified: Mapped[str | None] = mapped_column(String(64), nullable=True)
    checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    minio_text_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    text_length: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    search_vector: Mapped[Any] = mapped_column(TSVECTOR, nullable=True)
    index_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_synced_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    fingerprints: Mapped[list[LexicalFingerprint]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class CorpusSyncRun(Base):
    """Audit record for ELAKPI corpus synchronization runs."""

    __tablename__ = "corpus_sync_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running")
    started_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    items_processed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_indexed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_no_fulltext: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_unavailable: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class CorpusSyncCheckpoint(Base):
    """Persistent pagination checkpoint for resumable full-repository ELAKPI synchronization."""

    __tablename__ = "corpus_sync_checkpoints"

    sync_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    next_page: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_size: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    total_pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_elements: Mapped[int | None] = mapped_column(Integer, nullable=True)
    items_processed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_indexed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class LexicalFingerprint(Base):
    """Winnowing fingerprint hash and positional span for a corpus document."""

    __tablename__ = "lexical_fingerprints"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("corpus_documents.id", ondelete="CASCADE"), nullable=False
    )
    hash_value: Mapped[int] = mapped_column(BigInteger, nullable=False)
    token_pos: Mapped[int] = mapped_column(Integer, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)

    document: Mapped[CorpusDocument] = relationship(back_populates="fingerprints")

    __table_args__ = (
        Index("ix_lexical_fp_hash_doc", "hash_value", "document_id"),
        Index("ix_lexical_fp_doc_pos", "document_id", "token_pos"),
    )


class PlagiarismCheck(Base):
    """User check job lifecycle, stage, MinIO object references, and aggregated scores."""

    __tablename__ = "plagiarism_checks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    stage: Mapped[str] = mapped_column(String(64), nullable=False, default="queued")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    language_warning: Mapped[str | None] = mapped_column(Text, nullable=True)

    minio_input_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    minio_normalized_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    minio_report_key: Mapped[str | None] = mapped_column(String(512), nullable=True)

    lexical_coverage_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    semantic_coverage_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    semantic_avg_similarity: Mapped[float | None] = mapped_column(Float, nullable=True)
    semantic_max_similarity: Mapped[float | None] = mapped_column(Float, nullable=True)
    overall_matched_coverage_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    matched_sources_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    completed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="checks")
    matches: Mapped[list[CheckMatch]] = relationship(
        back_populates="check", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_checks_user_status", "user_id", "status"),
        Index("ix_checks_user_created", "user_id", "created_at"),
    )


class CheckMatch(Base):
    """Individual lexical or semantic match span linked to a check and source document."""

    __tablename__ = "check_matches"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    check_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("plagiarism_checks.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("corpus_documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    match_type: Mapped[str] = mapped_column(String(32), nullable=False)  # 'lexical' | 'semantic'
    user_char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    user_char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    source_char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    source_char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    similarity_score: Mapped[float] = mapped_column(Float, nullable=False)
    source_title: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    source_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    user_excerpt: Mapped[str] = mapped_column(Text, nullable=False)

    check: Mapped[PlagiarismCheck] = relationship(back_populates="matches")

    __table_args__ = (Index("ix_check_matches_check_pos", "check_id", "user_char_start"),)
