"""WebSocket connection management and task sync broadcasting."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from fastapi import WebSocket


class WebSocketService:
    """Manages WebSocket connections per user."""

    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect(self, user_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections[user_id].add(websocket)

    async def disconnect(self, user_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            if websocket in self._connections.get(user_id, set()):
                self._connections[user_id].remove(websocket)
            if not self._connections.get(user_id):
                self._connections.pop(user_id, None)

    async def broadcast(self, user_id: str, payload: dict[str, Any]) -> None:
        async with self._lock:
            conns = list(self._connections.get(user_id, set()))

        # send outside lock
        for ws in conns:
            try:
                await ws.send_json(payload)
            except Exception:
                # best-effort; caller may rely on disconnect cleanup
                pass
