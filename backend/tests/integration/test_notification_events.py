"""Integration tests for reminder/notification events.

We don't run a real Kafka broker in CI. These tests validate that:
- creating a task with a due_date emits a ReminderEvent via the producer
- the NotificationService can process a due reminder (simulated)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from src.models.task import TaskCreate
from src.services.notification_service import NotificationService
from src.services.task_service import TaskService


@pytest.mark.asyncio
async def test_create_task_with_due_date_emits_reminder_event(test_session, test_user):
    producer = AsyncMock()
    service = TaskService(test_session, event_producer=producer)

    due = datetime.now(timezone.utc) + timedelta(minutes=1)
    task = await service.create_task(
        TaskCreate(title="Due soon", description=None, due_date=due),
        test_user.id,
    )

    assert task.due_date == due
    assert producer.send_event.call_count >= 1


@pytest.mark.asyncio
async def test_notification_service_delivers_due_reminder(test_session, test_user):
    producer = AsyncMock()

    service = NotificationService(test_session, producer=producer)

    # Build a minimal reminder event due now
    from uuid import uuid4

    from src.schemas.event_schemas import EventMetadata, ReminderEvent, ReminderEventType

    event = ReminderEvent(
        event_id=str(uuid4()),
        event_type=ReminderEventType.REMINDER_SCHEDULED,
        task_id=uuid4(),
        user_id=test_user.id,
        timestamp=datetime.now(timezone.utc),
        scheduled_for=datetime.now(timezone.utc) - timedelta(seconds=1),
        data={},
        metadata=EventMetadata(correlation_id="cid", source="test", version=1),
    )

    await service.deliver(event)
    # Delivery outcome event emit is optional (producer may be None); here it's set.
    assert producer.send_event.call_count >= 1
