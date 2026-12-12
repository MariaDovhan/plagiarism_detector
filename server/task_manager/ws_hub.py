"""WebSocket connection hub delivering multi-check status updates per user."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class WebSocketHub:
    """Thread/async-safe registry mapping each user_id to active WebSocket connections."""

    def __init__(self) -> None:
        self._connections: dict[uuid.UUID, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect(self, user_id: uuid.UUID, websocket: WebSocket) -> None:
        """Register an accepted WebSocket for `user_id`."""
        async with self._lock:
            self._connections[user_id].add(websocket)
        logger.debug("WebSocket connected for user_id=%s", user_id)

    async def disconnect(self, user_id: uuid.UUID, websocket: WebSocket) -> None:
        """Unregister a WebSocket on close or error."""
        async with self._lock:
            conns = self._connections.get(user_id)
            if conns is not None:
                conns.discard(websocket)
                if not conns:
                    self._connections.pop(user_id, None)
        logger.debug("WebSocket disconnected for user_id=%s", user_id)

    async def broadcast_check_update(
        self,
        user_id: uuid.UUID,
        payload: dict[str, Any],
    ) -> None:
        """Send check status/stage update to all open WebSockets of `user_id`."""
        async with self._lock:
            targets = list(self._connections.get(user_id, ()))

        if not targets:
            return

        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(payload)
            except Exception:  # noqa: BLE001
                stale.append(ws)

        if stale:
            async with self._lock:
                conns = self._connections.get(user_id)
                if conns is not None:
                    for ws in stale:
                        conns.discard(ws)
                    if not conns:
                        self._connections.pop(user_id, None)
