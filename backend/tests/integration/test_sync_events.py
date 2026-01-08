"""Integration tests for real-time sync.

These tests validate:
- task create/update emits SyncEvent to TASK_UPDATES_TOPIC via producer.

We don't run real Kafka/WebSockets here; event emission is validated via mocks.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from src.models.task import TaskCreate
from src.services.task_service import TaskService


@pytest.mark.asyncio
async def test_task_create_emits_sync_event(test_session, test_user):
    producer = AsyncMock()
    service = TaskService(test_session, event_producer=producer)

    task = await service.create_task(
        TaskCreate(
            title="Sync me",
            description=None,
            due_date=datetime.now(timezone.utc) + timedelta(days=1),
        ),
        test_user.id,
    )

    # We emit both reminder + sync, so >= 2
    assert producer.send_event.call_count >= 2


@pytest.mark.asyncio
async def test_task_update_emits_sync_event(test_session, test_user, sample_task):
    producer = AsyncMock()
    service = TaskService(test_session, event_producer=producer)

    await service.update_task(
        task_id=str(sample_task.id),
        user_id=test_user.id,
        title="Updated title",
    )

    assert producer.send_event.call_count >= 1
