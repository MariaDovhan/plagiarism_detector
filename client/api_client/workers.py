"""QThread worker for non-blocking API calls from Qt views."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QThread, Signal

from client.api_client.http_client import ApiClientError


class ApiWorker(QThread):
    """Executes a callable on a QThread and emits succeeded/failed signals on completion."""

    succeeded = Signal(object)
    failed = Signal(str, object, object)  # message, status_code, error_code

    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def run(self) -> None:
        try:
            result = self._fn(*self._args, **self._kwargs)
            self.succeeded.emit(result)
        except ApiClientError as exc:
            self.failed.emit(exc.message, exc.status_code, exc.code)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"Неочікувана помилка клієнта: {exc}", None, None)
