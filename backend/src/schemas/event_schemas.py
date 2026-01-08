"""Event schemas for Redpanda (Kafka-compatible).

These are Pydantic models used to validate event payloads produced/consumed via
Kafka.

Additional event types are added in later phases (recurring, reminders, sync,
audit).
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class EventMetadata(BaseModel):
    """Common metadata attached to all events."""

    correlation_id: str = Field(..., description="Correlation ID for tracing")
    source: str = Field(..., description="Producer service identifier")
    version: int = Field(1, ge=1, description="Event schema version")


class TaskEventType(str, Enum):
    """Task state-change events."""

    TASK_CREATED = "task.created"
    TASK_UPDATED = "task.updated"
    TASK_COMPLETED = "task.completed"
    TASK_DELETED = "task.deleted"
    TASK_RESTORED = "task.restored"


class TaskEvent(BaseModel):
    """Schema for task-related events published to Kafka."""

    event_id: str = Field(..., description="Unique identifier for this event")
    event_type: TaskEventType
    task_id: UUID
    user_id: str
    timestamp: datetime
    data: dict[str, Any]
    metadata: EventMetadata


class RecurringTaskEventType(str, Enum):
    """Recurring task events."""

    RECURRING_TASK_COMPLETED = "recurring_task.completed"


class RecurringTaskEvent(BaseModel):
    """Event emitted when a recurring task is completed."""

    event_id: str
    event_type: RecurringTaskEventType
    task_id: UUID
    user_id: str
    timestamp: datetime
    data: dict[str, Any]  # includes recurrence_pattern_id and task snapshot
    metadata: EventMetadata


class ReminderEventType(str, Enum):
    """Reminder/notification events."""

    REMINDER_SCHEDULED = "reminder.scheduled"


class ReminderEvent(BaseModel):
    """Event emitted when a task with due_date should trigger a reminder."""

    event_id: str
    event_type: ReminderEventType
    task_id: UUID
    user_id: str
    timestamp: datetime
    # scheduled_for: when the reminder should be delivered (UTC)
    scheduled_for: datetime
    data: dict[str, Any]
    metadata: EventMetadata


class NotificationEventType(str, Enum):
    """Downstream notification delivery events."""

    NOTIFICATION_DELIVERED = "notification.delivered"
    NOTIFICATION_FAILED = "notification.failed"


class NotificationDeliveryEvent(BaseModel):
    """Event representing notification delivery outcome."""

    event_id: str
    event_type: NotificationEventType
    reminder_event_id: str
    task_id: UUID
    user_id: str
    timestamp: datetime
    data: dict[str, Any]
    metadata: EventMetadata


class SyncEventType(str, Enum):
    """Real-time sync events."""

    TASK_SYNC = "task.sync"


class SyncEvent(BaseModel):
    """Event emitted when a task change should be broadcast to connected clients."""

    event_id: str
    event_type: SyncEventType
    task_id: UUID
    user_id: str
    timestamp: datetime
    data: dict[str, Any]
    metadata: EventMetadata


class AuditEventType(str, Enum):
    """Audit log events."""

    TASK_OPERATION = "audit.task_operation"


class AuditEvent(BaseModel):
    """Audit event emitted for each task operation."""

    event_id: str
    event_type: AuditEventType
    task_id: UUID
    user_id: str
    timestamp: datetime
    data: dict[str, Any]
    metadata: EventMetadata


class AuditLogRetentionEventType(str, Enum):
    """Events related to retention jobs."""

    RETENTION_PURGE = "audit.retention_purge"


class AuditRetentionEvent(BaseModel):
    """Event emitted when audit retention purge runs."""

    event_id: str
    event_type: AuditLogRetentionEventType
    timestamp: datetime
    data: dict[str, Any]
    metadata: EventMetadata
