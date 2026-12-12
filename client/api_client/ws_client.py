"""QThread WebSocket client maintaining live updates across multiple active checks."""

from __future__ import annotations

import asyncio
import json
import ssl
from urllib.parse import quote

import websockets
from PySide6.QtCore import QThread, Signal

from client.config import ClientSettings, get_client_settings


class CheckWebSocketWorker(QThread):
    """
    Maintains a persistent authenticated WebSocket connection to `/ws/checks`,
    automatically reconnecting on drops and notifying the UI to resync via HTTP.
    """

    check_updated = Signal(dict)
    connection_state_changed = Signal(bool, str)  # connected, status_message
    reconnected = Signal()

    def __init__(self, token: str, settings: ClientSettings | None = None) -> None:
        super().__init__()
        self.token = token
        self.settings = settings or get_client_settings()
        self._stop_requested = False
        self._had_connected_before = False

    def stop(self) -> None:
        """Request worker shutdown cleanly."""
        self._stop_requested = True
        self.requestInterruption()

    def update_token(self, new_token: str) -> None:
        """Update the RAM access token used on subsequent WebSocket reconnects."""
        self.token = new_token

    def _build_ssl_context(self) -> ssl.SSLContext | None:
        ws_url = self.settings.client_ws_base_url.lower()
        if not ws_url.startswith("wss://"):
            return None
        verify = self.settings.resolve_ca_verify()
        if verify is False:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
        if isinstance(verify, str):
            return ssl.create_default_context(cafile=verify)
        return ssl.create_default_context()

    def run(self) -> None:
        asyncio.run(self._listen_loop())

    async def _listen_loop(self) -> None:
        ws_base = self.settings.client_ws_base_url.rstrip("/")
        ssl_ctx = self._build_ssl_context()
        backoff = 1.0

        while not self._stop_requested and not self.isInterruptionRequested():
            url = f"{ws_base}/ws/checks?token={quote(self.token, safe='')}"
            try:
                async with websockets.connect(
                    url,
                    ssl=ssl_ctx,
                    ping_interval=20,
                    ping_timeout=20,
                ) as ws:
                    backoff = 1.0
                    self.connection_state_changed.emit(True, "")
                    if self._had_connected_before:
                        self.reconnected.emit()
                    self._had_connected_before = True

                    while not self._stop_requested and not self.isInterruptionRequested():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        except TimeoutError:
                            continue
                        try:
                            data = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(data, dict) and data.get("type") == "check_update":
                            self.check_updated.emit(data)
            except websockets.InvalidStatus as exc:
                if getattr(exc, "response", None) and exc.response.status_code in {401, 403}:
                    self.connection_state_changed.emit(
                        False, "Сесія WebSocket недійсна. Увійдіть повторно."
                    )
                    return
                msg = (
                    f"Втрачено з'єднання з сервером. "
                    f"Повторне підключення через {int(backoff)} с..."
                )
                self.connection_state_changed.emit(False, msg)
            except Exception:  # noqa: BLE001
                msg = (
                    f"Втрачено з'єднання з сервером. "
                    f"Повторне підключення через {int(backoff)} с..."
                )
                self.connection_state_changed.emit(False, msg)

            if self._stop_requested or self.isInterruptionRequested():
                break

            await asyncio.sleep(backoff)
            backoff = min(backoff * 2.0, 15.0)
