"""FastAPI middleware for event correlation.

At the moment we primarily ensure a request_id exists so emitted events can
include correlation_id.
"""

from __future__ import annotations

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from src.core.logging import set_request_id


class EventCorrelationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        if not request.headers.get("x-request-id"):
            set_request_id()
        else:
            set_request_id(request.headers.get("x-request-id"))

        return await call_next(request)
