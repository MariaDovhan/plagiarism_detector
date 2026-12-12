"""MinIO S3-compatible UTF-8 object storage client with resilient error handling."""

from __future__ import annotations

import io
import json
import logging
from typing import Any

from minio import Minio
from minio.error import S3Error
from urllib3.exceptions import HTTPError as Urllib3HTTPError

from server.config import Settings, get_settings

logger = logging.getLogger(__name__)


class StorageUnavailableError(RuntimeError):
    """Raised when MinIO cannot be reached or fails an unexpected storage operation."""


class StorageObjectNotFoundError(FileNotFoundError):
    """Raised when a requested object key does not exist in MinIO."""


class MinIOStorage:
    """Thin wrapper around MinIO SDK for UTF-8 text and JSON report storage."""

    def __init__(
        self,
        endpoint: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        secure: bool = False,
    ) -> None:
        self.bucket = bucket
        self.client = Minio(
            endpoint=endpoint,
            access_key=access_key,
            secret_key=secret_key,
            secure=secure,
        )

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> MinIOStorage:
        """Construct storage client from application Settings."""
        cfg = settings or get_settings()
        return cls(
            endpoint=cfg.minio_endpoint,
            access_key=cfg.minio_access_key,
            secret_key=cfg.minio_secret_key,
            bucket=cfg.minio_bucket,
            secure=cfg.minio_secure,
        )

    @classmethod
    def from_worker_dict(cls, cfg: dict[str, Any]) -> MinIOStorage:
        """Construct storage client inside ProcessPoolExecutor worker processes."""
        return cls(
            endpoint=str(cfg["minio_endpoint"]),
            access_key=str(cfg["minio_access_key"]),
            secret_key=str(cfg["minio_secret_key"]),
            bucket=str(cfg["minio_bucket"]),
            secure=bool(cfg["minio_secure"]),
        )

    def ensure_bucket(self) -> None:
        """Ensure the configured bucket exists."""
        try:
            if not self.client.bucket_exists(self.bucket):
                self.client.make_bucket(self.bucket)
        except (S3Error, Urllib3HTTPError, OSError) as exc:
            logger.error("MinIO ensure_bucket failed: %s", exc)
            raise StorageUnavailableError("Сховище об'єктів MinIO тимчасово недоступне.") from exc

    def health_check(self) -> bool:
        """Return True if MinIO responds and bucket exists (or can be checked)."""
        try:
            self.client.bucket_exists(self.bucket)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("MinIO health check failed: %s", exc)
            return False

    def put_text(
        self, key: str, text: str, content_type: str = "text/plain; charset=utf-8"
    ) -> None:
        """Upload a UTF-8 string to MinIO."""
        data = text.encode("utf-8")
        self.ensure_bucket()
        try:
            self.client.put_object(
                bucket_name=self.bucket,
                object_name=key,
                data=io.BytesIO(data),
                length=len(data),
                content_type=content_type,
            )
        except (S3Error, Urllib3HTTPError, OSError) as exc:
            logger.error("MinIO put_text failed for key=%s: %s", key, exc)
            raise StorageUnavailableError(
                "Не вдалося зберегти текстові дані у сховищі MinIO."
            ) from exc

    def get_text(self, key: str) -> str:
        """Download a UTF-8 string from MinIO."""
        response = None
        try:
            response = self.client.get_object(self.bucket, key)
            raw = response.read()
            return raw.decode("utf-8")
        except S3Error as exc:
            if exc.code in {"NoSuchKey", "NoSuchBucket", "NoSuchObject"}:
                raise StorageObjectNotFoundError(
                    f"Об'єкт '{key}' відсутній у сховищі MinIO."
                ) from exc
            logger.error("MinIO S3Error get_text key=%s: %s", key, exc)
            raise StorageUnavailableError("Помилка звернення до сховища об'єктів MinIO.") from exc
        except (Urllib3HTTPError, OSError) as exc:
            logger.error("MinIO connection error get_text key=%s: %s", key, exc)
            raise StorageUnavailableError("Сховище об'єктів MinIO тимчасово недоступне.") from exc
        finally:
            if response is not None:
                response.close()
                response.release_conn()

    def get_text_slice(self, key: str, start: int, end: int, context_chars: int = 0) -> str:
        """Fetch full text and return a safe character slice [start:end] with optional context."""
        full_text = self.get_text(key)
        safe_start = max(0, start - context_chars)
        safe_end = min(len(full_text), end + context_chars)
        return full_text[safe_start:safe_end]

    def put_json(self, key: str, payload: dict[str, Any]) -> None:
        """Serialize a dict as UTF-8 JSON and store in MinIO."""
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
        self.put_text(key, serialized, content_type="application/json; charset=utf-8")

    def get_json(self, key: str) -> dict[str, Any]:
        """Load and deserialize a JSON object from MinIO."""
        raw = self.get_text(key)
        return json.loads(raw)

    def delete_object(self, key: str) -> None:
        """Delete a single object from MinIO, ignoring missing keys."""
        try:
            self.client.remove_object(self.bucket, key)
        except S3Error as exc:
            if exc.code in {"NoSuchKey", "NoSuchBucket", "NoSuchObject"}:
                return
            logger.warning("MinIO delete_object failed key=%s: %s", key, exc)
            raise StorageUnavailableError("Не вдалося видалити об'єкт зі сховища MinIO.") from exc
        except (Urllib3HTTPError, OSError) as exc:
            logger.warning("MinIO delete_object connection failed key=%s: %s", key, exc)
            raise StorageUnavailableError("Сховище об'єктів MinIO тимчасово недоступне.") from exc

    def delete_objects(self, keys: list[str]) -> None:
        """Best-effort delete of multiple keys from MinIO."""
        for key in keys:
            if key:
                self.delete_object(key)
