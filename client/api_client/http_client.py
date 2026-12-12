"""HTTP client communicating with the FastAPI server using RAM access JWT + keyring refresh."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from client.api_client.credential_store import CredentialStore
from client.config import ClientSettings, get_client_settings

_NO_AUTO_REFRESH_PATHS = frozenset(
    {
        "/api/v1/auth/login",
        "/api/v1/auth/register",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
    }
)


class ApiClientError(RuntimeError):
    """Structured error carrying user-friendly Ukrainian message and optional error code."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class ApiHttpClient:
    """Synchronous httpx wrapper keeping JWT access token exclusively in RAM."""

    def __init__(
        self,
        settings: ClientSettings | None = None,
        credential_store: CredentialStore | None = None,
        on_token_refreshed: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = settings or get_client_settings()
        self.base_url = self.settings.client_api_base_url.rstrip("/")
        self.verify = self.settings.resolve_ca_verify()
        self.credential_store = credential_store or CredentialStore()
        self.on_token_refreshed = on_token_refreshed
        self._refresh_lock = threading.Lock()
        # Short-lived JWT access token stored exclusively in process RAM
        self.token: str | None = None

    def set_token(self, token: str | None) -> None:
        self.token = token

    def _headers(self) -> dict[str, str]:
        if self.token:
            return {"Authorization": f"Bearer {self.token}"}
        return {}

    @staticmethod
    def _rewind_files(files: dict[str, Any] | None) -> None:
        if not files:
            return
        for val in files.values():
            if isinstance(val, tuple) and len(val) >= 2 and hasattr(val[1], "seek"):
                try:
                    val[1].seek(0)
                except OSError:
                    pass

    def _send_once(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None,
        files: dict[str, Any] | None,
        timeout: float,
    ) -> httpx.Response:
        try:
            with httpx.Client(verify=self.verify, timeout=timeout) as client:
                return client.request(
                    method=method,
                    url=url,
                    headers=self._headers(),
                    json=json_body,
                    files=files,
                )
        except httpx.TimeoutException as exc:
            raise ApiClientError(
                "Перевищено час очікування відповіді від сервера. Перевірте з'єднання."
            ) from exc
        except httpx.ConnectError as exc:
            raise ApiClientError(
                "Не вдалося підключитися до сервера. Перевірте, чи запущений сервер."
            ) from exc
        except httpx.HTTPError as exc:
            raise ApiClientError(f"Помилка мережевого з'єднання: {exc}") from exc

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        timeout: float = 30.0,
        allow_auto_refresh: bool = True,
    ) -> Any:
        url = f"{self.base_url}{path}"
        used_token = self.token
        resp = self._send_once(
            method,
            url,
            json_body=json_body,
            files=files,
            timeout=timeout,
        )

        # Transparently refresh expired RAM access token using Windows Credential Manager
        if (
            resp.status_code == 401
            and allow_auto_refresh
            and path not in _NO_AUTO_REFRESH_PATHS
        ):
            refreshed = False
            with self._refresh_lock:
                if self.token and self.token != used_token:
                    refreshed = True
                elif self.credential_store.load_refresh_token():
                    try:
                        self._refresh_session_unlocked()
                        refreshed = True
                    except ApiClientError:
                        refreshed = False

            if refreshed:
                self._rewind_files(files)
                resp = self._send_once(
                    method,
                    url,
                    json_body=json_body,
                    files=files,
                    timeout=timeout,
                )

        if resp.status_code == 204:
            return None

        try:
            data = resp.json()
        except ValueError:
            data = None

        if resp.status_code >= 400:
            message, code = self._extract_error(resp.status_code, data)
            raise ApiClientError(message=message, status_code=resp.status_code, code=code)

        return data

    def _refresh_session_unlocked(self, refresh_token: str | None = None) -> dict[str, Any]:
        rt = (refresh_token or "").strip() or self.credential_store.load_refresh_token()
        if not rt:
            raise ApiClientError(
                "Сесія відсутня. Увійдіть у систему.",
                status_code=401,
                code="unauthorized",
            )
        try:
            data: dict[str, Any] = self._request(
                "POST",
                "/api/v1/auth/refresh",
                json_body={"refresh_token": rt},
                allow_auto_refresh=False,
            )
        except ApiClientError as exc:
            if exc.status_code in {400, 401, 403}:
                self.token = None
                self.credential_store.delete_refresh_token()
            raise

        new_access = str(data["access_token"])
        new_refresh = str(data["refresh_token"])
        self.token = new_access
        self.credential_store.save_refresh_token(new_refresh)
        if self.on_token_refreshed is not None:
            self.on_token_refreshed(new_access)
        return data

    def refresh_session(self, refresh_token: str | None = None) -> dict[str, Any]:
        """Exchange stored refresh token for a new RAM access token and rotated refresh token."""
        with self._refresh_lock:
            return self._refresh_session_unlocked(refresh_token=refresh_token)

    @staticmethod
    def _extract_error(status_code: int, data: Any) -> tuple[str, str | None]:
        code: str | None = None
        if isinstance(data, dict):
            detail = data.get("detail")
            if isinstance(detail, dict):
                code = str(detail.get("code") or "") or None
                msg = str(detail.get("message") or detail.get("detail") or "Помилка запиту.")
                return msg, code
            if isinstance(detail, str) and detail.strip():
                return detail, None
            if isinstance(detail, list) and detail:
                first = detail[0]
                if isinstance(first, dict) and first.get("msg"):
                    return f"Помилка валідації: {first['msg']}", None

        if status_code == 401:
            return "Помилка автентифікації. Перевірте дані або увійдіть знову.", "unauthorized"
        if status_code == 403:
            return "Доступ заборонено.", "forbidden"
        if status_code == 404:
            return "Запитаний ресурс не знайдено.", "not_found"
        if status_code == 409:
            return "Операція неможлива через поточний стан ресурсу.", "conflict"
        if status_code == 503:
            return (
                "Сервіс бази даних або сховища MinIO тимчасово недоступний.",
                "service_unavailable",
            )
        return f"Помилка сервера (HTTP {status_code}). Спробуйте пізніше.", None

    def register(self, email: str, password: str, accepted_terms: bool) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/v1/auth/register",
            json_body={
                "email": email,
                "password": password,
                "accepted_terms": accepted_terms,
            },
        )

    def login(self, email: str, password: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/v1/auth/login",
            json_body={"email": email, "password": password},
        )

    def logout(self) -> dict[str, Any]:
        rt = self.credential_store.load_refresh_token()
        body = {"refresh_token": rt} if rt else None
        return self._request(
            "POST",
            "/api/v1/auth/logout",
            json_body=body,
            allow_auto_refresh=False,
        )

    def get_me(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/auth/me")

    def verify_email_token(self, token: str) -> dict[str, Any]:
        return self._request("POST", "/api/v1/auth/verify-email", json_body={"token": token})

    def resend_verification(self) -> dict[str, Any]:
        return self._request("POST", "/api/v1/auth/resend-verification")

    def extract_file_text(self, file_path: Path) -> dict[str, Any]:
        with file_path.open("rb") as handle:
            files = {"file": (file_path.name, handle, "application/octet-stream")}
            return self._request("POST", "/api/v1/files/extract", files=files, timeout=120.0)

    def create_check(self, text: str, title: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"text": text}
        if title:
            body["title"] = title
        return self._request("POST", "/api/v1/checks", json_body=body)

    def list_checks(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/v1/checks")

    def get_check_detail(self, check_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/v1/checks/{check_id}")

    def get_check_report(self, check_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/v1/checks/{check_id}/report")

    def rename_check(self, check_id: str, title: str) -> dict[str, Any]:
        return self._request(
            "PATCH",
            f"/api/v1/checks/{check_id}",
            json_body={"title": title},
        )

    def delete_check(self, check_id: str) -> None:
        self._request("DELETE", f"/api/v1/checks/{check_id}")
