"""Task sync event consumer.

Consumes SyncEvent events and broadcasts them over WebSockets.
"""

from __future__ import annotations

from src.core.events import EventConsumer
from src.core.kafka_config import kafka_settings
from src.core.logging import get_logger
from src.schemas.event_schemas import SyncEvent
from src.services.websocket_service import WebSocketService


logger = get_logger(__name__)


def build_sync_consumer() -> EventConsumer[SyncEvent]:
    return EventConsumer(
        topic=kafka_settings.TASK_UPDATES_TOPIC,
        group_id=kafka_settings.WEBSOCKET_CONSUMER_GROUP,
        client_id="websocket-sync-consumer",
        value_model=SyncEvent,
    )


async def handle_sync_event(service: WebSocketService, event: SyncEvent) -> None:
    await service.broadcast(
        user_id=event.user_id,
        payload={
            "type": event.event_type,
            "task_id": str(event.task_id),
            "timestamp": event.timestamp.isoformat(),
            "data": event.data,
        },
    )

    logger.info(
        "Broadcasted sync event",
        extra={"user_id": event.user_id, "task_id": str(event.task_id), "event_id": event.event_id},
    )
