"""WebSocket routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from src.auth import get_current_user
from src.models.user import User
from src.services.websocket_service import WebSocketService


router = APIRouter(prefix="/ws", tags=["websocket"])


@router.websocket("/tasks")
async def ws_tasks(
    websocket: WebSocket,
    current_user: User = Depends(get_current_user),
):
    service: WebSocketService = websocket.app.state.websocket_service

    await service.connect(current_user.id, websocket)
    try:
        # Passive connection: client only receives broadcasts.
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        await service.disconnect(current_user.id, websocket)
