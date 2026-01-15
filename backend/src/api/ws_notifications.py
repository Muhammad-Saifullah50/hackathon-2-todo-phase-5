"""WebSocket connection handler for real-time notifications."""

import asyncio
import json
import logging
from typing import Dict, Set
from datetime import datetime

from fastapi import WebSocket, WebSocketDisconnect
from dapr.clients import DaprClient

logger = logging.getLogger(__name__)


class ConnectionManager:
    """Manage WebSocket connections for real-time notifications."""

    def __init__(self):
        self.active_connections: Dict[str, Set[WebSocket]] = {}  # user_id -> set of connections

    async def connect(self, websocket: WebSocket, user_id: str):
        """Add a new WebSocket connection for a user."""
        await websocket.accept()

        if user_id not in self.active_connections:
            self.active_connections[user_id] = set()

        self.active_connections[user_id].add(websocket)
        logger.info(f"WebSocket connected for user {user_id}. Total connections: {len(self.active_connections[user_id])}")

    def disconnect(self, websocket: WebSocket, user_id: str):
        """Remove a WebSocket connection for a user."""
        if user_id in self.active_connections:
            self.active_connections[user_id].discard(websocket)

            # Clean up empty user sets
            if not self.active_connections[user_id]:
                del self.active_connections[user_id]

        logger.info(f"WebSocket disconnected for user {user_id}")

    async def broadcast_to_user(self, message: dict, user_id: str):
        """Broadcast a message to all WebSocket connections for a specific user."""
        if user_id in self.active_connections:
            disconnected = set()

            for connection in self.active_connections[user_id].copy():
                try:
                    await connection.send_text(json.dumps(message))
                except Exception as e:
                    logger.warning(f"Error sending message to user {user_id}: {e}")
                    disconnected.add(connection)

            # Remove disconnected connections
            for connection in disconnected:
                self.disconnect(connection, user_id)


# Global connection manager instance
manager = ConnectionManager()


class WebSocketNotificationHandler:
    """Handle WebSocket connections and integrate with Dapr pub/sub for real-time notifications."""

    def __init__(self):
        self.manager = manager
        self.running = False
        self.subscriber_task = None

    async def handle_websocket_connection(self, websocket: WebSocket, user_id: str):
        """Handle an incoming WebSocket connection for a user."""
        await self.manager.connect(websocket, user_id)

        try:
            # Keep the connection alive
            while True:
                # We don't expect to receive messages from clients in this basic implementation
                # but we'll keep the connection open to receive server-sent notifications
                data = await websocket.receive_text()
                # Optionally handle client-to-server messages here if needed
                logger.debug(f"Received message from user {user_id}: {data}")

        except WebSocketDisconnect:
            self.manager.disconnect(websocket, user_id)
            logger.info(f"WebSocket disconnected for user {user_id}")
        except Exception as e:
            self.manager.disconnect(websocket, user_id)
            logger.error(f"WebSocket error for user {user_id}: {e}")

    async def start_dapr_subscriber(self):
        """Start listening for Dapr pub/sub events to forward to WebSocket clients."""
        if self.running:
            logger.warning("Dapr subscriber already running")
            return

        self.running = True
        logger.info("Starting Dapr pub/sub subscriber for WebSocket notifications")

        # Start the subscriber loop in the background
        self.subscriber_task = asyncio.create_task(self._dapr_subscription_loop())

    async def stop_dapr_subscriber(self):
        """Stop the Dapr pub/sub subscriber."""
        if not self.running:
            return

        self.running = False
        if self.subscriber_task:
            self.subscriber_task.cancel()
            try:
                await self.subscriber_task
            except asyncio.CancelledError:
                logger.info("Dapr subscriber task cancelled")

        logger.info("Stopped Dapr pub/sub subscriber")

    async def _dapr_subscription_loop(self):
        """Main loop for listening to Dapr pub/sub events."""
        while self.running:
            try:
                # Subscribe to task-related topics
                # This would normally use Dapr's pub/sub subscriber pattern
                # For now, we'll simulate with a periodic check or direct subscription
                # when a proper Dapr subscriber is set up

                # In a real implementation, this would use Dapr's gRPC extension
                # to subscribe to specific topics and forward to WebSockets
                await asyncio.sleep(1)  # Placeholder - in reality, this would be event-driven

            except Exception as e:
                logger.error(f"Error in Dapr subscription loop: {e}")
                if self.running:
                    await asyncio.sleep(5)  # Wait before retrying

    async def handle_task_event(self, event_data: dict):
        """Handle incoming task events and forward to appropriate WebSocket connections."""
        try:
            # Extract user_id from the event data
            user_id = event_data.get("user_id")
            if not user_id:
                logger.warning("Task event missing user_id, cannot forward to WebSocket")
                return

            # Prepare the message to send to WebSocket
            message = {
                "type": "task_event",
                "timestamp": datetime.utcnow().isoformat(),
                "event_data": event_data
            }

            # Broadcast to all WebSocket connections for this user
            await self.manager.broadcast_to_user(message, user_id)
            logger.info(f"Forwarded task event to user {user_id}")

        except Exception as e:
            logger.error(f"Error handling task event: {e}")


# Global instance for use in the application
websocket_notification_handler = WebSocketNotificationHandler()