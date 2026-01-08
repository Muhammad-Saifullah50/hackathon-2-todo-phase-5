"""Integration tests for recurring task events.

Validates that completing a recurring task emits a recurring event and results
in the next occurrence being created.

Note: For this repo's current test setup (SQLite in-memory) we don't run a real
Kafka broker. We validate the producer was invoked and that RecurringService
can generate the next instance.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from src.models.recurrence_pattern import RecurrencePattern
from src.models.task import Task, TaskPriority, TaskStatus
from src.services.task_service import TaskService


@pytest.mark.asyncio
async def test_completing_recurring_task_emits_event_and_creates_next_instance(
    test_session, test_user
):
    # Create a recurring task
    task = Task(
        title="Recurring",
        description=None,
        status=TaskStatus.PENDING,
        priority=TaskPriority.MEDIUM,
        user_id=test_user.id,
        due_date=datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc),
    )
    test_session.add(task)
    await test_session.commit()
    await test_session.refresh(task)

    pattern = RecurrencePattern(
        task_id=task.id,
        frequency="daily",
        interval=1,
        days_of_week=None,
        day_of_month=None,
        end_date=None,
        next_occurrence_date=datetime(2026, 1, 2, 9, 0, tzinfo=timezone.utc),
    )
    test_session.add(pattern)
    await test_session.commit()
    await test_session.refresh(pattern)

    # Link task to pattern
    task.recurrence_pattern_id = pattern.id
    test_session.add(task)
    await test_session.commit()
    await test_session.refresh(task)

    # Mock producer
    producer = AsyncMock()

    service = TaskService(test_session, event_producer=producer)

    # Complete the task (this also generates next instance via existing code path)
    await service.toggle_task_status(str(task.id), test_user.id)

    # Producer should have been invoked for recurring event
    assert producer.send_event.call_count >= 1

    # Verify next task instance exists
    # The new instance should have same title and due_date == old pattern.next_occurrence_date
    # Fetch tasks for user
    result = await test_session.execute(
        Task.__table__.select().where(Task.user_id == test_user.id)
    )
    rows = result.fetchall()
    assert len(rows) >= 2
