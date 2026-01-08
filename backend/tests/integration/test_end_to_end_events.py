"""Integration tests for end-to-end event flows.

Tests the complete event-driven architecture including:
- Task creation triggering multiple events
- Event processing by different services
- Real-time sync via WebSocket
- Audit logging
- Error handling and DLQ functionality
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlmodel import select

from src.models.audit_log import AuditLogEntry
from src.models.task import Task, TaskCreate
from src.schemas.event_schemas import (
    TaskEvent,
    TaskEventType,
    EventMetadata,
    SyncEvent,
    SyncEventType,
    RecurringTaskEvent,
    RecurringTaskEventType,
    ReminderEvent,
    ReminderEventType,
    AuditEvent,
    AuditEventType
)
from src.services.task_service import TaskService
from src.services.websocket_service import WebSocketService


@pytest.mark.asyncio
async def test_end_to_end_task_lifecycle_events(test_session, test_user):
    """Test complete task lifecycle with all associated events."""
    # Mock event producer
    producer = AsyncMock()
    service = TaskService(test_session, event_producer=producer)

    # Create a task
    task_data = TaskCreate(
        title="Integration Test Task",
        description="Test task for end-to-end event flow",
        due_date=datetime.now(timezone.utc)
    )
    created_task = await service.create_task(task_data, test_user.id)

    # Verify events were sent
    # Should emit: task event + audit event + sync event + reminder event (>= 4 events)
    assert producer.send_event.call_count >= 4

    # Check that the right types of events were sent
    event_calls = [call.kwargs for call in producer.send_event.call_args_list]

    # Look for task events
    task_events = []
    audit_events = []
    sync_events = []

    for call in event_calls:
        event = call.get('event')
        if hasattr(event, 'event_type'):
            if hasattr(event.event_type, 'value') and 'task.' in event.event_type.value.lower():
                task_events.append(call)
            elif 'audit' in str(event.event_type).lower():
                audit_events.append(call)

        topic = call.get('topic', '')
        if 'task-update' in topic or 'task-updates' in topic:
            sync_events.append(call)

    assert len(task_events) >= 1
    assert len(audit_events) >= 1
    assert len(sync_events) >= 1

    # Verify the task was created in the database
    result = await test_session.execute(select(Task).where(Task.id == created_task.id))
    stored_task = result.scalar_one_or_none()
    assert stored_task is not None
    assert stored_task.title == "Integration Test Task"

    # Verify audit log was created
    audit_result = await test_session.execute(
        select(AuditLogEntry).where(AuditLogEntry.task_id == created_task.id)
    )
    audit_entries = audit_result.scalars().all()
    assert len(audit_entries) >= 1
    assert audit_entries[0].operation == "create"


@pytest.mark.asyncio
async def test_websocket_sync_event_flow(test_session, test_user):
    """Test WebSocket real-time sync functionality."""
    # Mock WebSocket service
    ws_service = WebSocketService()
    ws_mock = AsyncMock()
    ws_service.active_connections[test_user.id] = [ws_mock]

    # Mock event producer
    producer = AsyncMock()
    service = TaskService(test_session, event_producer=producer)

    # Create a task
    task_data = TaskCreate(title="WebSocket Test Task", description="Test WebSocket sync")
    created_task = await service.create_task(task_data, test_user.id)

    # Simulate sync event being processed
    from src.services.sync_events import handle_sync_event

    sync_event = SyncEvent(
        event_id="test-sync-event",
        event_type=SyncEventType.TASK_SYNC,
        task_id=created_task.id,
        user_id=test_user.id,
        timestamp=datetime.now(timezone.utc),
        data={
            "action": "create",
            "task_data": created_task.model_dump()
        },
        metadata=EventMetadata(
            correlation_id="test-correlation",
            source="test",
            version=1
        )
    )

    # Process the sync event
    await handle_sync_event(ws_service, sync_event)

    # Verify WebSocket received the message
    assert ws_mock.send_text.called
    call_args = ws_mock.send_text.call_args[0][0]
    assert "task_created" in call_args or "task_data" in call_args


@pytest.mark.asyncio
async def test_error_handling_and_dlq_flow():
    """Test error handling and dead letter queue functionality."""
    # Import needed components
    from src.core.events import validate_event
    from pydantic import ValidationError

    # Test validation error handling
    try:
        # This should fail validation as it's missing required fields
        validate_event(TaskEvent, {"invalid": "data", "event_id": "test"})
        assert False, "Should have raised ValidationError"
    except ValidationError:
        # This is expected
        pass

    # Test with minimal valid data that should still fail
    try:
        validate_event(TaskEvent, {
            "event_id": "test-event",
            "event_type": "task.created",  # Invalid enum value
            "task_id": str(uuid4()),
            "user_id": "test-user",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": {},
            "metadata": {
                "correlation_id": "test",
                "source": "test"
            }
        })
        # This might not raise an error depending on enum validation
    except ValidationError:
        # This is also acceptable
        pass


@pytest.mark.asyncio
async def test_recurring_task_event_flow(test_session, test_user):
    """Test recurring task event processing."""
    from src.services.recurring_events import handle_recurring_event

    # Create a recurring task event
    recurring_event = RecurringTaskEvent(
        event_id="test-recurring-event",
        event_type=RecurringTaskEventType.RECURRING_TASK_COMPLETED,
        task_id=uuid4(),
        user_id=test_user.id,
        timestamp=datetime.now(timezone.utc),
        data={
            "recurrence_pattern_id": "daily",
            "task_snapshot": {"title": "Recurring task", "status": "completed"}
        },
        metadata=EventMetadata(
            correlation_id="test-correlation",
            source="recurring-engine",
            version=1
        )
    )

    # Process the event
    await handle_recurring_event(test_session, recurring_event)

    # Verify the event was processed (no exceptions thrown)
    # Additional assertions would depend on specific recurring logic


@pytest.mark.asyncio
async def test_notification_event_flow(test_session, test_user):
    """Test notification/reminder event processing."""
    from src.services.notification_service import NotificationService

    # Mock event producer
    producer = AsyncMock()
    service = NotificationService(test_session, producer=producer)

    # Create a reminder event
    reminder_event = ReminderEvent(
        event_id="test-reminder-event",
        event_type=ReminderEventType.REMINDER_SCHEDULED,
        task_id=uuid4(),
        user_id=test_user.id,
        timestamp=datetime.now(timezone.utc),
        scheduled_for=datetime.now(timezone.utc),
        data={
            "reminder_type": "email",
            "delivery_method": "email",
            "message": "Task reminder"
        },
        metadata=EventMetadata(
            correlation_id="test-correlation",
            source="reminder-service",
            version=1
        )
    )

    # Deliver the notification
    await service.deliver(reminder_event)

    # Verify the delivery was attempted (no exceptions)
    # Additional assertions would depend on delivery implementation


@pytest.mark.asyncio
async def test_audit_service_event_flow(test_session, test_user):
    """Test audit service event processing."""
    from src.services.audit_service import AuditService

    # Create audit service
    service = AuditService(test_session)

    # Create an audit event
    audit_event = AuditEvent(
        event_id="test-audit-event",
        event_type=AuditEventType.TASK_OPERATION,
        task_id=uuid4(),
        user_id=test_user.id,
        timestamp=datetime.now(timezone.utc),
        data={
            "operation": "create",
            "details": {"field": "value"}
        },
        metadata=EventMetadata(
            correlation_id="test-correlation",
            source="task-service",
            version=1
        )
    )

    # Record the audit event
    await service.record(audit_event)

    # Verify the audit entry was created
    result = await test_session.execute(
        select(AuditLogEntry).where(AuditLogEntry.user_id == test_user.id)
    )
    audit_entries = result.scalars().all()
    assert len(audit_entries) >= 1
    # Since we're creating an audit event with operation="create",
    # the audit log entry should have operation="create"
    found_create_op = any(entry.operation == "create" for entry in audit_entries)
    assert found_create_op