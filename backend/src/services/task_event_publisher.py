"""Task Event Publisher Service for Dapr pub/sub integration."""

import json
import logging
from typing import Dict, Any, Optional
from datetime import datetime
from uuid import uuid4

from dapr.clients import DaprClient
from fastapi import HTTPException, status

from src.models.task_event import EventType, TaskEventCreate

logger = logging.getLogger(__name__)


class TaskEventPublisherService:
    """Service for publishing task events via Dapr pub/sub."""

    def __init__(self, dapr_client: Optional[DaprClient] = None):
        """Initialize the task event publisher service.

        Args:
            dapr_client: Optional Dapr client instance. If not provided, a new client will be created.
        """
        self._dapr_client = dapr_client

    @property
    def dapr_client(self) -> DaprClient:
        """Get or create Dapr client instance."""
        if self._dapr_client is None:
            self._dapr_client = DaprClient()
        return self._dapr_client

    async def publish_task_event(
        self,
        task_id: str,
        event_type: EventType,
        user_id: str,
        payload: Dict[str, Any],
        correlation_id: Optional[str] = None,
        pubsub_name: str = "kafka-pubsub"
    ) -> bool:
        """Publish a task event via Dapr pub/sub.

        Args:
            task_id: ID of the associated task
            event_type: Type of event (created, updated, deleted)
            user_id: ID of the user who triggered the event
            payload: Event-specific data containing task information
            correlation_id: Optional correlation ID for request tracing
            pubsub_name: Name of the pub/sub component to use

        Returns:
            True if the event was published successfully, False otherwise
        """
        if not correlation_id:
            correlation_id = str(uuid4())

        event_data = {
            "id": str(uuid4()),
            "task_id": task_id,
            "event_type": event_type.value,
            "payload": payload,
            "timestamp": datetime.utcnow().isoformat(),
            "correlation_id": correlation_id,
            "user_id": user_id
        }

        try:
            # Publish event via Dapr pub/sub
            with self.dapr_client as client:
                await client.publish_event_async(
                    pubsub_name=pubsub_name,
                    topic_name="task-events",
                    data=json.dumps(event_data),
                    data_content_type="application/json"
                )

            logger.info(f"Published {event_type.value} event for task {task_id}")
            return True

        except Exception as e:
            logger.error(f"Failed to publish {event_type.value} event for task {task_id}: {str(e)}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to publish {event_type.value} event: {str(e)}"
            )

    async def publish_task_created_event(
        self,
        task_id: str,
        user_id: str,
        task_data: Dict[str, Any],
        correlation_id: Optional[str] = None
    ) -> bool:
        """Publish a task created event.

        Args:
            task_id: ID of the created task
            user_id: ID of the user who created the task
            task_data: Task data to include in the event
            correlation_id: Optional correlation ID for request tracing

        Returns:
            True if the event was published successfully, False otherwise
        """
        return await self.publish_task_event(
            task_id=task_id,
            event_type=EventType.CREATED,
            user_id=user_id,
            payload=task_data,
            correlation_id=correlation_id
        )

    async def publish_task_updated_event(
        self,
        task_id: str,
        user_id: str,
        task_data: Dict[str, Any],
        correlation_id: Optional[str] = None
    ) -> bool:
        """Publish a task updated event.

        Args:
            task_id: ID of the updated task
            user_id: ID of the user who updated the task
            task_data: Updated task data to include in the event
            correlation_id: Optional correlation ID for request tracing

        Returns:
            True if the event was published successfully, False otherwise
        """
        return await self.publish_task_event(
            task_id=task_id,
            event_type=EventType.UPDATED,
            user_id=user_id,
            payload=task_data,
            correlation_id=correlation_id
        )

    async def publish_task_deleted_event(
        self,
        task_id: str,
        user_id: str,
        task_data: Dict[str, Any],
        correlation_id: Optional[str] = None
    ) -> bool:
        """Publish a task deleted event.

        Args:
            task_id: ID of the deleted task
            user_id: ID of the user who deleted the task
            task_data: Task data to include in the event
            correlation_id: Optional correlation ID for request tracing

        Returns:
            True if the event was published successfully, False otherwise
        """
        return await self.publish_task_event(
            task_id=task_id,
            event_type=EventType.DELETED,
            user_id=user_id,
            payload=task_data,
            correlation_id=correlation_id
        )


# Global instance for dependency injection
task_event_publisher_service = TaskEventPublisherService()