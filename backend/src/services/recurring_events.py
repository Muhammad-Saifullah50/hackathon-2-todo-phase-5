"""Recurring task event consumer.

Consumes recurring task events and triggers creation of the next task instance.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.events import EventConsumer
from src.db.session import DatabaseSessionManager
from src.core.kafka_config import kafka_settings
from src.core.logging import get_logger
from src.schemas.event_schemas import RecurringTaskEvent
from src.services.recurring_service import RecurringService


logger = get_logger(__name__)


def build_recurring_consumer(_: DatabaseSessionManager) -> EventConsumer[RecurringTaskEvent]:
    return EventConsumer(
        topic=kafka_settings.RECURRING_TASKS_TOPIC,
        group_id=kafka_settings.RECURRING_TASK_CONSUMER_GROUP,
        client_id="recurring-task-consumer",
        value_model=RecurringTaskEvent,
    )


async def handle_recurring_event(db: AsyncSession, event: RecurringTaskEvent) -> None:
    service = RecurringService(db)
    await service.generate_next_instance(event.task_id)
    logger.info(
        "Generated next recurring instance",
        extra={
            "task_id": str(event.task_id),
            "user_id": event.user_id,
            "event_id": event.event_id,
        },
    )
