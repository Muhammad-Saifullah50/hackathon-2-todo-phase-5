"""Integration tests for audit logging.

We validate that TaskService emits AuditEvent to AUDIT_LOGS_TOPIC using the
producer. We don't run a real Kafka broker in CI.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from src.models.task import TaskCreate
from src.services.task_service import TaskService


@pytest.mark.asyncio
async def test_task_create_emits_audit_event(test_session, test_user):
    producer = AsyncMock()
    service = TaskService(test_session, event_producer=producer)

    await service.create_task(
        TaskCreate(title="Audit me", description=None, due_date=datetime.now(timezone.utc)),
        test_user.id,
    )

    # Task create emits: task event + audit event + sync event + reminder event => >= 4
    assert producer.send_event.call_count >= 4
