"""Notification service.

Consumes reminder events and performs push notification delivery.

For this hackathon implementation, delivery is simulated by logging.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.events import EventConsumer, EventProducer, new_event_id, utcnow
from src.core.kafka_config import kafka_settings
from src.core.logging import get_logger, get_request_id
from src.schemas.event_schemas import (
    EventMetadata,
    NotificationDeliveryEvent,
    NotificationEventType,
    ReminderEvent,
)


logger = get_logger(__name__)


class NotificationService:
    """Consumes ReminderEvent and sends notifications."""

    def __init__(self, db: AsyncSession, producer: EventProducer | None = None) -> None:
        self.db = db
        self.producer = producer

    async def deliver(self, event: ReminderEvent) -> None:
        # Basic scheduling: only deliver once scheduled time is due.
        now = datetime.now(timezone.utc)
        if event.scheduled_for > now:
            # Not due yet; in a real system we'd delay/requeue.
            return

        try:
            # Placeholder for real push service integration.
            logger.info(
                "Push notification delivered",
                extra={
                    "task_id": str(event.task_id),
                    "user_id": event.user_id,
                    "scheduled_for": event.scheduled_for.isoformat(),
                },
            )

            await self._emit_delivery_outcome(
                event=event,
                outcome=NotificationEventType.NOTIFICATION_DELIVERED,
                details={"delivered_at": utcnow().isoformat()},
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("Notification delivery failed", extra={"error": str(e)})
            await self._emit_delivery_outcome(
                event=event,
                outcome=NotificationEventType.NOTIFICATION_FAILED,
                details={"error": str(e)},
            )

    async def _emit_delivery_outcome(
        self,
        *,
        event: ReminderEvent,
        outcome: NotificationEventType,
        details: dict[str, str],
    ) -> None:
        if self.producer is None:
            return

        delivery_event = NotificationDeliveryEvent(
            event_id=new_event_id(),
            event_type=outcome,
            reminder_event_id=event.event_id,
            task_id=event.task_id,
            user_id=event.user_id,
            timestamp=utcnow(),
            data=details,
            metadata=EventMetadata(
                correlation_id=get_request_id() or new_event_id(),
                source="notification-service",
                version=1,
            ),
        )

        # Reuse audit topic for now, or add dedicated topic later.
        await self.producer.send_event(
            topic=kafka_settings.AUDIT_LOGS_TOPIC,
            key=str(event.user_id),
            event=delivery_event,
        )


def build_reminder_consumer() -> EventConsumer[ReminderEvent]:
    return EventConsumer(
        topic=kafka_settings.REMINDERS_TOPIC,
        group_id=kafka_settings.NOTIFICATION_CONSUMER_GROUP,
        client_id="notification-consumer",
        value_model=ReminderEvent,
    )
