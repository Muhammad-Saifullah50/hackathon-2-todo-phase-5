# Data Model: Event-Driven Architecture with Kafka/Redpanda

## Event Schemas

### Task Event
```python
from datetime import datetime
from enum import Enum
from uuid import UUID
from typing import Optional, Any, Dict
from pydantic import BaseModel

class TaskEventType(str, Enum):
    TASK_CREATED = "task.created"
    TASK_UPDATED = "task.updated"
    TASK_COMPLETED = "task.completed"
    TASK_DELETED = "task.deleted"
    TASK_RESTORED = "task.restored"

class TaskEvent(BaseModel):
    """Schema for task-related events published to Kafka."""

    event_type: TaskEventType
    task_id: UUID
    user_id: str
    timestamp: datetime
    correlation_id: str
    task_data: Dict[str, Any]
    operation_metadata: Optional[Dict[str, Any]] = None
```

### Recurring Task Event
```python
from datetime import datetime
from enum import Enum
from uuid import UUID
from typing import Optional
from pydantic import BaseModel

class RecurringTaskEventType(str, Enum):
    RECURRING_TASK_GENERATED = "recurring_task.generated"
    RECURRING_PATTERN_UPDATED = "recurring_pattern.updated"

class RecurringTaskEvent(BaseModel):
    """Schema for recurring task events published to Kafka."""

    event_type: RecurringTaskEventType
    original_task_id: UUID
    new_task_id: Optional[UUID] = None
    user_id: str
    timestamp: datetime
    correlation_id: str
    pattern_data: Dict[str, Any]
    next_occurrence_date: Optional[datetime] = None
```

### Reminder Event
```python
from datetime import datetime
from enum import Enum
from uuid import UUID
from typing import Optional
from pydantic import BaseModel

class ReminderEventType(str, Enum):
    REMINDER_SCHEDULED = "reminder.scheduled"
    REMINDER_TRIGGERED = "reminder.triggered"
    REMINDER_CANCELLED = "reminder.cancelled"

class ReminderEvent(BaseModel):
    """Schema for reminder events published to Kafka."""

    event_type: ReminderEventType
    task_id: UUID
    user_id: str
    timestamp: datetime
    correlation_id: str
    title: str
    due_at: datetime
    remind_at: datetime
    notification_method: str  # email, push, sms
    user_preferences: Optional[Dict[str, Any]] = None
```

### Audit Event
```python
from datetime import datetime
from enum import Enum
from uuid import UUID
from typing import Optional, Dict, Any
from pydantic import BaseModel

class AuditEventType(str, Enum):
    TASK_CREATED = "audit.task.created"
    TASK_UPDATED = "audit.task.updated"
    TASK_COMPLETED = "audit.task.completed"
    TASK_DELETED = "audit.task.deleted"

class AuditEvent(BaseModel):
    """Schema for audit events published to Kafka."""

    event_type: AuditEventType
    user_id: str
    operation: str  # create, update, delete, complete
    resource_type: str  # task, user, etc.
    resource_id: UUID
    timestamp: datetime
    correlation_id: str
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    original_data: Optional[Dict[str, Any]] = None
    updated_data: Optional[Dict[str, Any]] = None
```

### Real-time Sync Event
```python
from datetime import datetime
from enum import Enum
from uuid import UUID
from typing import Optional, Dict, Any
from pydantic import BaseModel

class SyncEventType(str, Enum):
    TASK_CREATED_SYNC = "sync.task.created"
    TASK_UPDATED_SYNC = "sync.task.updated"
    TASK_COMPLETED_SYNC = "sync.task.completed"
    TASK_DELETED_SYNC = "sync.task.deleted"

class SyncEvent(BaseModel):
    """Schema for real-time sync events published to Kafka."""

    event_type: SyncEventType
    task_id: UUID
    user_id: str
    action: str
    timestamp: datetime
    correlation_id: str
    task_data: Dict[str, Any]
    session_id: Optional[str] = None
```

## Kafka Topics

### Topic: task-events
- **Purpose**: All task CRUD operations
- **Partitions**: 3 (for scalability)
- **Retention**: 7 days
- **Producers**: Task service, Recurring task service
- **Consumers**: Recurring task service, Audit service

### Topic: reminders
- **Purpose**: Scheduled reminder triggers
- **Partitions**: 3
- **Retention**: 1 day
- **Producers**: Task service (when due dates set)
- **Consumers**: Notification service

### Topic: task-updates
- **Purpose**: Real-time client synchronization
- **Partitions**: 3
- **Retention**: 1 hour
- **Producers**: Task service
- **Consumers**: WebSocket service

### Topic: audit-logs
- **Purpose**: Complete audit trail
- **Partitions**: 3
- **Retention**: 30 days (compliance)
- **Producers**: All services that modify data
- **Consumers**: Audit service, Compliance tools

## Service Data Models

### Recurring Task Pattern Model (Enhanced)
```python
from datetime import datetime
from uuid import UUID
from typing import Optional, List
from pydantic import BaseModel

class RecurrencePattern(BaseModel):
    """Model for recurring task patterns."""

    id: UUID
    task_id: UUID
    frequency: str  # daily, weekly, monthly, yearly
    interval: int
    days_of_week: Optional[List[int]] = None  # 0=Monday, 6=Sunday
    day_of_month: Optional[int] = None
    end_date: Optional[datetime] = None
    occurrence_count: Optional[int] = None  # Max occurrences
    created_at: datetime
    updated_at: datetime
    next_occurrence_date: Optional[datetime] = None
```

### Notification Configuration Model
```python
from typing import List, Optional, Dict, Any
from pydantic import BaseModel

class NotificationPreferences(BaseModel):
    """Model for user notification preferences."""

    user_id: str
    channels: List[str]  # email, push, sms
    default_timing: int  # minutes before due time (default: 15)
    channel_preferences: Optional[Dict[str, Any]] = None
    timezone: str  # e.g., "America/New_York"
    created_at: str
    updated_at: str
```

### Audit Log Model
```python
from datetime import datetime
from typing import Optional, Dict, Any
from pydantic import BaseModel

class AuditLogEntry(BaseModel):
    """Model for audit log entries."""

    id: str
    user_id: str
    operation: str
    resource_type: str
    resource_id: str
    timestamp: datetime
    ip_address: Optional[str]
    user_agent: Optional[str]
    original_data: Optional[Dict[str, Any]]
    updated_data: Optional[Dict[str, Any]]
    metadata: Optional[Dict[str, Any]]
```

## Validation Rules

### Task Event Validation
- `event_type` must be one of the defined enum values
- `task_id` and `user_id` must be present
- `timestamp` must be within reasonable bounds
- `correlation_id` must be a valid UUID string

### Recurring Task Validation
- `frequency` must be one of: daily, weekly, monthly, yearly
- `interval` must be a positive integer
- If `frequency` is weekly, `days_of_week` must contain valid day numbers (0-6)
- If `frequency` is monthly, `day_of_month` must be 1-31
- `end_date` must be after current date if specified

### Reminder Event Validation
- `remind_at` must be before `due_at`
- `notification_method` must be one of supported channels
- `user_id` must exist in the system

## State Transitions

### Task State Transitions
- PENDING → COMPLETED (when task is marked complete)
- COMPLETED → PENDING (when task is marked incomplete)
- Any state → DELETED (when task is soft deleted)
- DELETED → PENDING (when task is restored)

### Recurring Task State Transitions
- ACTIVE → ENDED (when occurrence limit reached or end date passed)
- ACTIVE → PAUSED (when pattern is temporarily disabled)
- PAUSED → ACTIVE (when pattern is re-enabled)

### Event Processing States
- PUBLISHED → PROCESSING → COMPLETED
- PUBLISHED → PROCESSING → FAILED → RETRY
- PUBLISHED → PROCESSING → FAILED → DEAD_LETTER