# Event-Driven Architecture API Documentation

## Overview

The TodoMore application implements an event-driven architecture using Redpanda (Kafka-compatible) for asynchronous communication between services. This document describes the event schemas, topics, and API endpoints related to the event system.

## Event Topics

| Topic Name | Purpose | Consumers |
|------------|---------|-----------|
| `task-events` | Task lifecycle events (created, updated, completed, deleted) | Recurring task engine, Audit service, Notification service, WebSocket sync |
| `recurring-tasks` | Events for recurring task processing | Recurring task engine |
| `reminders` | Reminder and notification events | Notification service |
| `task-updates` | Real-time sync events for WebSocket connections | WebSocket sync service |
| `audit-logs` | Audit trail events for compliance | Audit service |
| `dead-letter` | Failed events that couldn't be processed | Monitoring and manual intervention |

## Event Schemas

### Task Events

```json
{
  "event_id": "string",
  "event_type": "task.created | task.updated | task.completed | task.deleted | task.restored",
  "task_id": "UUID",
  "user_id": "string",
  "timestamp": "ISO 8601 datetime",
  "data": {
    "previous_state": {},
    "current_state": {},
    "changes": {}
  },
  "metadata": {
    "correlation_id": "string",
    "source": "string",
    "version": 1
  }
}
```

### Recurring Task Events

```json
{
  "event_id": "string",
  "event_type": "recurring_task.completed",
  "task_id": "UUID",
  "user_id": "string",
  "timestamp": "ISO 8601 datetime",
  "data": {
    "recurrence_pattern_id": "string",
    "task_snapshot": {}
  },
  "metadata": {
    "correlation_id": "string",
    "source": "string",
    "version": 1
  }
}
```

### Reminder Events

```json
{
  "event_id": "string",
  "event_type": "reminder.scheduled",
  "task_id": "UUID",
  "user_id": "string",
  "timestamp": "ISO 8601 datetime",
  "scheduled_for": "ISO 8601 datetime",
  "data": {
    "reminder_type": "email | push | webhook",
    "delivery_method": "string",
    "message": "string"
  },
  "metadata": {
    "correlation_id": "string",
    "source": "string",
    "version": 1
  }
}
```

### Sync Events

```json
{
  "event_id": "string",
  "event_type": "task.sync",
  "task_id": "UUID",
  "user_id": "string",
  "timestamp": "ISO 8601 datetime",
  "data": {
    "action": "create | update | delete | restore",
    "task_data": {}
  },
  "metadata": {
    "correlation_id": "string",
    "source": "string",
    "version": 1
  }
}
```

### Audit Events

```json
{
  "event_id": "string",
  "event_type": "audit.task_operation",
  "task_id": "UUID",
  "user_id": "string",
  "timestamp": "ISO 8601 datetime",
  "data": {
    "operation": "create | update | delete | complete",
    "details": {}
  },
  "metadata": {
    "correlation_id": "string",
    "source": "string",
    "version": 1
  }
}
```

## WebSocket Endpoints

### Real-time Task Sync

Connect to: `/ws/tasks/{user_id}`

#### Messages Sent to Client

- **Task Created**: `{ "type": "task_created", "data": { ...task_data } }`
- **Task Updated**: `{ "type": "task_updated", "data": { ...task_data } }`
- **Task Deleted**: `{ "type": "task_deleted", "data": { "task_id": "..." } }`
- **Task Restored**: `{ "type": "task_restored", "data": { ...task_data } }`
- **Error**: `{ "type": "error", "message": "..." }`

## Configuration

### Environment Variables

```bash
# Kafka/Redpanda connection
KAFKA_BOOTSTRAP_SERVERS=localhost:9092

# Topic names (defaults)
TASK_EVENTS_TOPIC=task-events
RECURRING_TASKS_TOPIC=recurring-tasks
REMINDERS_TOPIC=reminders
TASK_UPDATES_TOPIC=task-updates
AUDIT_LOGS_TOPIC=audit-logs
DLQ_TOPIC=dead-letter

# Consumer groups
RECURRING_TASK_CONSUMER_GROUP=recurring-task-service
NOTIFICATION_CONSUMER_GROUP=notification-service
AUDIT_CONSUMER_GROUP=audit-service
WEBSOCKET_CONSUMER_GROUP=websocket-service
```

### Service Startup

The following services start automatically with the main application:

- **Recurring Task Engine**: Processes recurring tasks based on schedule
- **Notification Service**: Handles reminder delivery via email, push notifications
- **WebSocket Sync Service**: Broadcasts task changes to connected clients
- **Audit Service**: Records all task operations for compliance

## Error Handling and Monitoring

### Dead Letter Queue (DLQ)

Failed events that exceed retry attempts are sent to the `dead-letter` topic for manual inspection and processing.

### Metrics Available

- **Producer Metrics**:
  - `events_sent`: Total events sent successfully
  - `events_failed`: Total events that failed to send
  - `average_send_time_ms`: Average time to send an event

- **Consumer Metrics**:
  - `events_processed`: Total events processed successfully
  - `events_failed`: Total events that failed after retries
  - `events_dlq`: Total events sent to dead letter queue
  - `invalid_events`: Total events rejected due to validation errors

### Health Checks

Monitor service health at `/health` endpoint which includes event system status.

## Development Setup

### Local Development

Start Redpanda locally:
```bash
docker-compose up redpanda
```

Create topics automatically with the startup script:
```bash
python scripts/create_topics.py
```

### Testing

Run integration tests for event-driven features:
```bash
pytest tests/integration/
```

## Production Considerations

- Configure proper resource limits for Redpanda containers
- Set up monitoring and alerting for event processing delays
- Implement backup strategies for event data
- Use SSL/TLS encryption for production environments
- Configure appropriate retention policies for topics
- Set up proper consumer group management