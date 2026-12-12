"""Initial database schema: users, tokens, ELAKPI corpus, Winnowing fingerprints, tsvector, checks.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=512), nullable=False),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("verification_token", sa.String(length=128), nullable=True),
        sa.Column("verification_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "accepted_terms_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_index("ix_users_verification_token", "users", ["verification_token"], unique=False)

    op.create_table(
        "revoked_tokens",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("jti", sa.String(length=64), nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "revoked_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_revoked_tokens_jti", "revoked_tokens", ["jti"], unique=True)

    op.create_table(
        "refresh_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"], unique=False)
    op.create_index(
        "ix_refresh_tokens_token_hash", "refresh_tokens", ["token_hash"], unique=True
    )

    op.create_table(
        "corpus_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("elakpi_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("authors", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("published_date", sa.String(length=64), nullable=True),
        sa.Column("source_url", sa.String(length=1024), nullable=False),
        sa.Column("remote_last_modified", sa.String(length=64), nullable=True),
        sa.Column("checksum", sa.String(length=64), nullable=True),
        sa.Column("metadata_checksum", sa.String(length=64), nullable=True),
        sa.Column("minio_text_key", sa.String(length=512), nullable=True),
        sa.Column("text_length", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True),
        sa.Column(
            "index_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_corpus_documents_elakpi_id", "corpus_documents", ["elakpi_id"], unique=True)
    op.create_index(
        "ix_corpus_documents_index_status", "corpus_documents", ["index_status"], unique=False
    )
    op.execute(
        "CREATE INDEX ix_corpus_documents_search_vector "
        "ON corpus_documents USING gin (search_vector)"
    )

    op.create_table(
        "corpus_sync_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default=sa.text("'running'")
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("items_processed", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("items_indexed", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("items_skipped", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("items_no_fulltext", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("items_unavailable", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("items_failed", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_error", sa.Text(), nullable=True),
    )

    op.create_table(
        "corpus_sync_checkpoints",
        sa.Column("sync_key", sa.String(length=64), primary_key=True, nullable=False),
        sa.Column("next_page", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("page_size", sa.Integer(), nullable=False, server_default=sa.text("50")),
        sa.Column("total_pages", sa.Integer(), nullable=True),
        sa.Column("total_elements", sa.Integer(), nullable=True),
        sa.Column("items_processed", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("items_indexed", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )

    op.create_table(
        "lexical_fingerprints",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("corpus_documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("hash_value", sa.BigInteger(), nullable=False),
        sa.Column("token_pos", sa.Integer(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
    )
    op.create_index("ix_lexical_fp_hash_doc", "lexical_fingerprints", ["hash_value", "document_id"])
    op.create_index("ix_lexical_fp_doc_pos", "lexical_fingerprints", ["document_id", "token_pos"])

    op.create_table(
        "plagiarism_checks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default=sa.text("'queued'")
        ),
        sa.Column(
            "stage", sa.String(length=64), nullable=False, server_default=sa.text("'queued'")
        ),
        sa.Column("progress", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("char_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("language_warning", sa.Text(), nullable=True),
        sa.Column("minio_input_key", sa.String(length=512), nullable=True),
        sa.Column("minio_normalized_key", sa.String(length=512), nullable=True),
        sa.Column("minio_report_key", sa.String(length=512), nullable=True),
        sa.Column("lexical_coverage_pct", sa.Float(), nullable=True),
        sa.Column("semantic_coverage_pct", sa.Float(), nullable=True),
        sa.Column("semantic_avg_similarity", sa.Float(), nullable=True),
        sa.Column("semantic_max_similarity", sa.Float(), nullable=True),
        sa.Column("overall_matched_coverage_pct", sa.Float(), nullable=True),
        sa.Column("matched_sources_count", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_checks_user_status", "plagiarism_checks", ["user_id", "status"])
    op.create_index("ix_checks_user_created", "plagiarism_checks", ["user_id", "created_at"])

    op.create_table(
        "check_matches",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "check_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("plagiarism_checks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("corpus_documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("match_type", sa.String(length=32), nullable=False),
        sa.Column("user_char_start", sa.Integer(), nullable=False),
        sa.Column("user_char_end", sa.Integer(), nullable=False),
        sa.Column("source_char_start", sa.Integer(), nullable=False),
        sa.Column("source_char_end", sa.Integer(), nullable=False),
        sa.Column("similarity_score", sa.Float(), nullable=False),
        sa.Column("source_title", sa.Text(), nullable=False),
        sa.Column("source_url", sa.String(length=1024), nullable=False),
        sa.Column("source_excerpt", sa.Text(), nullable=False),
        sa.Column("user_excerpt", sa.Text(), nullable=False),
    )
    op.create_index("ix_check_matches_check_pos", "check_matches", ["check_id", "user_char_start"])


def downgrade() -> None:
    op.drop_index("ix_check_matches_check_pos", table_name="check_matches")
    op.drop_table("check_matches")
    op.drop_index("ix_checks_user_created", table_name="plagiarism_checks")
    op.drop_index("ix_checks_user_status", table_name="plagiarism_checks")
    op.drop_table("plagiarism_checks")
    op.drop_index("ix_lexical_fp_doc_pos", table_name="lexical_fingerprints")
    op.drop_index("ix_lexical_fp_hash_doc", table_name="lexical_fingerprints")
    op.drop_table("lexical_fingerprints")
    op.drop_table("corpus_sync_checkpoints")
    op.drop_table("corpus_sync_runs")
    op.execute("DROP INDEX IF EXISTS ix_corpus_documents_search_vector")
    op.drop_index("ix_corpus_documents_index_status", table_name="corpus_documents")
    op.drop_index("ix_corpus_documents_elakpi_id", table_name="corpus_documents")
    op.drop_table("corpus_documents")
    op.drop_index("ix_refresh_tokens_token_hash", table_name="refresh_tokens")
    op.drop_index("ix_refresh_tokens_user_id", table_name="refresh_tokens")
    op.drop_table("refresh_tokens")
    op.drop_index("ix_revoked_tokens_jti", table_name="revoked_tokens")
    op.drop_table("revoked_tokens")
    op.drop_index("ix_users_verification_token", table_name="users")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
