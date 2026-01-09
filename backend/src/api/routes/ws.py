"""WebSocket routes."""

from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from src.models.user import User
from src.services.websocket_service import WebSocketService


async def get_current_user_from_token(token: str):
    """Helper to get user from token string."""
    from fastapi import HTTPException, status
    from sqlalchemy.ext.asyncio import AsyncSession
    from src.db.session import get_db
    from src.auth import get_current_user, HTTPAuthorizationCredentials
    from fastapi.security import HTTPBearer

    # Create a session and get the user
    async for session in get_db():
        try:
            # Create a mock credentials object with the token
            credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

            # Call the existing get_current_user function
            return await get_current_user(credentials, session)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Could not validate credentials",
                headers={"WWW-Authenticate": "Bearer"},
            )


router = APIRouter(prefix="/ws", tags=["websocket"])


@router.websocket("/tasks")
async def ws_tasks(
    websocket: WebSocket,
):
    # Extract token from query parameters
    # The token should be in the format: ?token=actual_token_value
    token = websocket.query_params.get("token")

    if not token:
        await websocket.close(code=1008, reason="Authentication token required")
        return

    try:
        current_user = await get_current_user_from_token(token)
    except Exception:
        await websocket.close(code=1008, reason="Invalid authentication token")
        return

    service: WebSocketService = websocket.app.state.websocket_service

    await service.connect(current_user.id, websocket)
    try:
        # Passive connection: client only receives broadcasts.
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        await service.disconnect(current_user.id, websocket)
