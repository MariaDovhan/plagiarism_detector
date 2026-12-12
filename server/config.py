"""Application configuration loaded from environment variables and `.env`."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Centralized configuration for server, workers, storage, and ML models."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # PostgreSQL + pgvector
    database_url: str = Field(
        default="postgresql+asyncpg://plagiarism:plagiarism_dev_pass@localhost:5433/plagiarism_db"
    )
    sync_database_url: str = Field(
        default="postgresql+psycopg2://plagiarism:plagiarism_dev_pass@localhost:5433/plagiarism_db"
    )

    # MinIO (S3-compatible)
    minio_endpoint: str = Field(default="localhost:9000")
    minio_access_key: str = Field(default="minioadmin")
    minio_secret_key: str = Field(default="minioadmin_dev_pass")
    minio_bucket: str = Field(default="plagiarism-detector")
    minio_secure: bool = Field(default=False)

    # JWT Access + Refresh Tokens & Password Hashing
    jwt_secret_key: str = Field(default="dev-only-change-me-to-32-plus-random-chars")
    jwt_algorithm: str = Field(default="HS256")
    jwt_access_expire_minutes: int = Field(default=30)
    jwt_refresh_expire_days: int = Field(default=14)

    # SMTP Email Verification
    smtp_enabled: bool = Field(default=True)
    smtp_host: str = Field(default="localhost")
    smtp_port: int = Field(default=1025)
    smtp_user: str = Field(default="")
    smtp_password: str = Field(default="")
    smtp_use_tls: bool = Field(default=False)
    smtp_from_email: str = Field(default="noreply@plagiarism-detector.local")
    public_base_url: str = Field(default="https://localhost:8443")

    # Server & TLS
    server_host: str = Field(default="127.0.0.1")
    server_port: int = Field(default=8443)
    tls_enabled: bool = Field(default=True)
    ssl_certfile: str = Field(default="certs/server.crt")
    ssl_keyfile: str = Field(default="certs/server.key")

    # Text Validation
    min_text_length: int = Field(default=300)
    max_text_length: int = Field(default=500_000)
    max_file_size_bytes: int = Field(default=52_428_800)  # 50 MB

    # Task Manager & Process Pool
    max_concurrent_checks_per_user: int = Field(default=3)
    worker_pool_size: int = Field(default=2)
    startup_recovery_mode: Literal["fail", "requeue"] = Field(default="fail")

    # Lexical Search (Winnowing)
    winnowing_shingle_k: int = Field(default=5)
    winnowing_window_w: int = Field(default=4)
    lexical_min_match_shingles: int = Field(default=2)
    lexical_max_token_gap: int = Field(default=12)
    lexical_max_candidates: int = Field(default=50)

    # Path 2 Search (tsvector/BM25 + RKR-GST + Sentence Stem Containment)
    path2_top_candidates: int = Field(default=20)
    path2_min_sentence_stems: int = Field(default=6)
    path2_sentence_containment_threshold: float = Field(default=0.65)
    path2_sentence_jaccard_threshold: float = Field(default=0.45)
    path2_gst_min_stems: int = Field(default=6)

    # ELAKPI Corpus Sync (DSpace 7+ REST API)
    elakpi_api_base_url: str = Field(default="https://ela.kpi.ua/server/api")
    elakpi_request_delay_sec: float = Field(default=0.15)
    elakpi_max_retries: int = Field(default=3)
    elakpi_page_size: int = Field(default=50)

    # Logging
    log_level: str = Field(default="INFO")

    def resolve_path(self, raw_path: str) -> Path:
        """Resolve relative paths against the project root directory."""
        path = Path(raw_path)
        if path.is_absolute():
            return path
        return PROJECT_ROOT / path

    def to_worker_dict(self) -> dict[str, object]:
        """Serialize settings needed inside ProcessPoolExecutor worker processes."""
        return {
            "sync_database_url": self.sync_database_url,
            "minio_endpoint": self.minio_endpoint,
            "minio_access_key": self.minio_access_key,
            "minio_secret_key": self.minio_secret_key,
            "minio_bucket": self.minio_bucket,
            "minio_secure": self.minio_secure,
            "winnowing_shingle_k": self.winnowing_shingle_k,
            "winnowing_window_w": self.winnowing_window_w,
            "lexical_min_match_shingles": self.lexical_min_match_shingles,
            "lexical_max_token_gap": self.lexical_max_token_gap,
            "lexical_max_candidates": self.lexical_max_candidates,
            "path2_top_candidates": self.path2_top_candidates,
            "path2_min_sentence_stems": self.path2_min_sentence_stems,
            "path2_sentence_containment_threshold": self.path2_sentence_containment_threshold,
            "path2_sentence_jaccard_threshold": self.path2_sentence_jaccard_threshold,
            "path2_gst_min_stems": self.path2_gst_min_stems,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
