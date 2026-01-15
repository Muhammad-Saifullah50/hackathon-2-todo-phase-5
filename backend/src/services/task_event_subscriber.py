"""Task Event Subscriber Service for Dapr pub/sub integration."""

import json
import logging
from typing import Dict, Any, Callable, Awaitable, Optional
from datetime import datetime

from dapr.ext.grpc import App
from dapr.clients import DaprClient
from fastapi import HTTPException, status

logger = logging.getLogger(__name__)


class TaskEventSubscriberService:
    """Service for subscribing to task events via Dapr pub/sub."""

    def __init__(self, dapr_client: Optional[DaprClient] = None):
        """Initialize the task event subscriber service.

        Args:
            dapr_client: Optional Dapr client instance. If not provided, a new client will be created.
        """
        self._dapr_client = dapr_client
        self._event_handlers: Dict[str, Callable[[Dict[str, Any]], Awaitable[None]]] = {}
        self.app = App()

    @property
    def dapr_client(self) -> DaprClient:
        """Get or create Dapr client instance."""
        if self._dapr_client is None:
            self._dapr_client = DaprClient()
        return self._dapr_client

    def register_event_handler(self, event_type: str, handler: Callable[[Dict[str, Any]], Awaitable[None]]):
        """Register an event handler for a specific event type.

        Args:
            event_type: Type of event (created, updated, deleted)
            handler: Async function to handle the event
        """
        self._event_handlers[event_type] = handler
        logger.info(f"Registered handler for {event_type} events")

    async def handle_task_event(self, event_data: Dict[str, Any]):
        """Handle an incoming task event.

        Args:
            event_data: Event data dictionary containing event information
        """
        event_type = event_data.get("event_type", "")
        handler = self._event_handlers.get(event_type)

        if handler:
            try:
                await handler(event_data)
                logger.info(f"Successfully handled {event_type} event for task {event_data.get('task_id')}")
            except Exception as e:
                logger.error(f"Error handling {event_type} event for task {event_data.get('task_id')}: {str(e)}")
                # Re-raise to allow Dapr to handle retries
                raise
        else:
            logger.warning(f"No handler registered for event type: {event_type}")

    def setup_dapr_subscription(self, topic_name: str = "task-events", pubsub_name: str = "kafka-pubsub"):
        """Set up Dapr pub/sub subscription for task events.

        Args:
            topic_name: Name of the topic to subscribe to
            pubsub_name: Name of the pub/sub component
        """

        @self.app.subscribe(pubsub_name=pubsub_name, topic=topic_name)
        async def task_events_handler(event_data: Dict[str, Any]):
            """Handle incoming task events from Dapr pub/sub."""
            logger.info(f"Received task event: {event_data.get('event_type')} for task {event_data.get('task_id')}")

            # If event_data is a string (which is common from Dapr), parse it
            if isinstance(event_data, str):
                try:
                    event_data = json.loads(event_data)
                except json.JSONDecodeError as e:
                    logger.error(f"Failed to parse event data: {e}")
                    return

            await self.handle_task_event(event_data)

    async def start_listening(self):
        """Start the Dapr app to listen for events."""
        try:
            # Note: This would typically be called from a main function or startup event
            logger.info("Starting Dapr event listener for task events")
            # self.app.run() # This would block, so we don't call it here
        except Exception as e:
            logger.error(f"Error starting event listener: {str(e)}")
            raise

    def get_subscriptions(self):
        """Get list of configured subscriptions (for Dapr to discover).

        Returns:
            List of subscription configurations
        """
        return [
            {
                'pubsubname': 'kafka-pubsub',
                'topic': 'task-events',
                'route': '/task-events'
            }
        ]


# Global instance for dependency injection
task_event_subscriber_service = TaskEventSubscriberService()