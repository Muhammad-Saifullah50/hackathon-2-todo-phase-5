"""Reminder notification service using Dapr pub/sub.

This module provides notification delivery for task reminders using Dapr's
pub/sub building block, with support for different channels and priority levels.
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional
from datetime import datetime
from enum import Enum
from dataclasses import dataclass
import json

from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client
from src.services.task_event_publisher import task_event_publisher_service

logger = logging.getLogger(__name__)


class NotificationChannel(Enum):
    """Types of notification channels."""

    EMAIL = "email"
    SMS = "sms"
    PUSH = "push"
    WEBHOOK = "webhook"
    IN_APP = "in_app"


class NotificationPriority(Enum):
    """Priority levels for notifications."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class NotificationStatus(Enum):
    """Status of notification delivery."""

    PENDING = "pending"
    SENT = "sent"
    DELIVERED = "delivered"
    FAILED = "failed"
    EXPIRED = "expired"


@dataclass
class ReminderNotification:
    """Representation of a reminder notification."""

    id: str
    task_id: str
    user_id: str
    channel: NotificationChannel
    title: str
    message: str
    priority: NotificationPriority
    scheduled_time: datetime
    sent_time: Optional[datetime] = None
    delivered_time: Optional[datetime] = None
    status: NotificationStatus = NotificationStatus.PENDING
    retry_count: int = 0
    max_retries: int = 3
    error_message: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


class ReminderNotificationConfig:
    """Configuration for reminder notification service."""

    def __init__(
        self,
        default_channel: NotificationChannel = NotificationChannel.IN_APP,
        max_concurrent_sends: int = 10,
        retry_delay_base: float = 1.0,  # seconds
        webhook_timeout: float = 30.0,  # seconds
        email_retry_limit: int = 3,
        sms_retry_limit: int = 2,
        push_retry_limit: int = 3
    ):
        self.default_channel = default_channel
        self.max_concurrent_sends = max_concurrent_sends
        self.retry_delay_base = retry_delay_base
        self.webhook_timeout = webhook_timeout
        self.email_retry_limit = email_retry_limit
        self.sms_retry_limit = sms_retry_limit
        self.push_retry_limit = push_retry_limit


class ReminderNotificationService:
    """Service for delivering reminder notifications using Dapr pub/sub."""

    def __init__(self, config: Optional[ReminderNotificationConfig] = None, dapr_client=None):
        self.config = config or ReminderNotificationConfig()
        self.dapr_client = dapr_client or dapr_service_client
        self._running = False
        self._sender_task: Optional[asyncio.Task] = None
        self._notification_queue: asyncio.Queue = asyncio.Queue()
        self._active_sends: Dict[str, asyncio.Task] = {}

    async def start_sender(self):
        """Start the notification sender service."""
        if self._running:
            logger.warning("Notification sender is already running")
            return

        self._running = True
        self._sender_task = asyncio.create_task(self._sender_loop())
        logger.info("Reminder notification sender started")

    async def stop_sender(self):
        """Stop the notification sender service."""
        if not self._running:
            logger.warning("Notification sender is not running")
            return

        self._running = False

        # Cancel the sender loop
        if self._sender_task:
            self._sender_task.cancel()
            try:
                await self._sender_task
            except asyncio.CancelledError:
                pass

        # Cancel all active sends
        for notif_id, task in self._active_sends.items():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        self._active_sends.clear()
        logger.info("Reminder notification sender stopped")

    async def _sender_loop(self):
        """Main sender loop that processes notifications from the queue."""
        while self._running:
            try:
                # Get notification from queue
                notification = await asyncio.wait_for(
                    self._notification_queue.get(),
                    timeout=1.0  # Check running status every second
                )

                # Check if we're at max concurrent sends
                while len(self._active_sends) >= self.config.max_concurrent_sends:
                    await asyncio.sleep(0.1)

                # Send notification asynchronously
                send_task = asyncio.create_task(self._send_notification(notification))
                self._active_sends[notification.id] = send_task

                # Add callback to remove from active sends when done
                def remove_completed_send(notif_id):
                    if notif_id in self._active_sends:
                        del self._active_sends[notif_id]

                send_task.add_done_callback(lambda f, nid=notification.id: remove_completed_send(nid))

            except asyncio.TimeoutError:
                # Continue loop to check if still running
                continue
            except Exception as e:
                logger.error(f"Error in sender loop: {e}")
                await asyncio.sleep(1.0)  # Brief pause before continuing

    async def _send_notification(self, notification: ReminderNotification):
        """Send a single notification via the appropriate channel."""
        try:
            # Update status to sending
            notification.status = NotificationStatus.SENT
            notification.sent_time = datetime.utcnow()
            await self._save_notification(notification)

            # Send via appropriate channel
            success = await self._deliver_via_channel(notification)

            if success:
                notification.status = NotificationStatus.DELIVERED
                notification.delivered_time = datetime.utcnow()
            else:
                # Handle failure
                notification.retry_count += 1
                if notification.retry_count >= self._get_max_retries(notification.channel):
                    notification.status = NotificationStatus.FAILED
                    notification.error_message = f"Max retries ({notification.retry_count}) exceeded"
                else:
                    # Retry with exponential backoff
                    delay = self.config.retry_delay_base * (2 ** notification.retry_count)
                    await asyncio.sleep(delay)
                    # Add back to queue for retry
                    await self._notification_queue.put(notification)
                    return  # Don't save here as it's queued for retry

            await self._save_notification(notification)

        except Exception as e:
            logger.error(f"Error sending notification {notification.id}: {e}")
            notification.status = NotificationStatus.FAILED
            notification.error_message = str(e)
            notification.updated_at = datetime.utcnow()
            await self._save_notification(notification)

    async def _deliver_via_channel(self, notification: ReminderNotification) -> bool:
        """Deliver notification via the specified channel."""
        try:
            if notification.channel == NotificationChannel.EMAIL:
                return await self._deliver_email(notification)
            elif notification.channel == NotificationChannel.SMS:
                return await self._deliver_sms(notification)
            elif notification.channel == NotificationChannel.PUSH:
                return await self._deliver_push(notification)
            elif notification.channel == NotificationChannel.WEBHOOK:
                return await self._deliver_webhook(notification)
            elif notification.channel == NotificationChannel.IN_APP:
                return await self._deliver_in_app(notification)
            else:
                logger.error(f"Unsupported notification channel: {notification.channel}")
                return False

        except Exception as e:
            logger.error(f"Error delivering notification via {notification.channel}: {e}")
            return False

    async def _deliver_email(self, notification: ReminderNotification) -> bool:
        """Deliver notification via email."""
        # In a real implementation, this would call an email service
        # For this example, we'll simulate by publishing an event
        email_data = {
            "notification_id": notification.id,
            "user_id": notification.user_id,
            "subject": notification.title,
            "body": notification.message,
            "priority": notification.priority.value,
            "timestamp": datetime.utcnow().isoformat()
        }

        # Publish email event via Dapr pub/sub
        await task_event_publisher_service.publish_task_event(
            event_type="email_notification",
            task_id=notification.task_id,
            user_id=notification.user_id,
            payload=email_data
        )

        logger.info(f"Email notification sent for {notification.id}")
        return True

    async def _deliver_sms(self, notification: ReminderNotification) -> bool:
        """Deliver notification via SMS."""
        # In a real implementation, this would call an SMS service
        sms_data = {
            "notification_id": notification.id,
            "user_id": notification.user_id,
            "message": notification.message,
            "priority": notification.priority.value,
            "timestamp": datetime.utcnow().isoformat()
        }

        # Publish SMS event via Dapr pub/sub
        await task_event_publisher_service.publish_task_event(
            event_type="sms_notification",
            task_id=notification.task_id,
            user_id=notification.user_id,
            payload=sms_data
        )

        logger.info(f"SMS notification sent for {notification.id}")
        return True

    async def _deliver_push(self, notification: ReminderNotification) -> bool:
        """Deliver notification via push notification."""
        # In a real implementation, this would call a push notification service
        push_data = {
            "notification_id": notification.id,
            "user_id": notification.user_id,
            "title": notification.title,
            "body": notification.message,
            "priority": notification.priority.value,
            "timestamp": datetime.utcnow().isoformat()
        }

        # Publish push event via Dapr pub/sub
        await task_event_publisher_service.publish_task_event(
            event_type="push_notification",
            task_id=notification.task_id,
            user_id=notification.user_id,
            payload=push_data
        )

        logger.info(f"Push notification sent for {notification.id}")
        return True

    async def _deliver_webhook(self, notification: ReminderNotification) -> bool:
        """Deliver notification via webhook."""
        # In a real implementation, this would make an HTTP request to the webhook URL
        webhook_data = {
            "notification_id": notification.id,
            "user_id": notification.user_id,
            "task_id": notification.task_id,
            "title": notification.title,
            "message": notification.message,
            "priority": notification.priority.value,
            "timestamp": datetime.utcnow().isoformat()
        }

        # For simulation, publish to pub/sub instead
        await task_event_publisher_service.publish_task_event(
            event_type="webhook_notification",
            task_id=notification.task_id,
            user_id=notification.user_id,
            payload=webhook_data
        )

        logger.info(f"Webhook notification sent for {notification.id}")
        return True

    async def _deliver_in_app(self, notification: ReminderNotification) -> bool:
        """Deliver notification via in-app notification."""
        # Publish to the in-app notification topic
        in_app_data = {
            "notification_id": notification.id,
            "user_id": notification.user_id,
            "task_id": notification.task_id,
            "title": notification.title,
            "message": notification.message,
            "priority": notification.priority.value,
            "timestamp": datetime.utcnow().isoformat()
        }

        # Publish in-app notification event via Dapr pub/sub
        await task_event_publisher_service.publish_task_event(
            event_type="in_app_notification",
            task_id=notification.task_id,
            user_id=notification.user_id,
            payload=in_app_data
        )

        logger.info(f"In-app notification sent for {notification.id}")
        return True

    def _get_max_retries(self, channel: NotificationChannel) -> int:
        """Get max retries for a specific channel."""
        if channel == NotificationChannel.EMAIL:
            return self.config.email_retry_limit
        elif channel == NotificationChannel.SMS:
            return self.config.sms_retry_limit
        elif channel == NotificationChannel.PUSH:
            return self.config.push_retry_limit
        else:
            return self.config.max_retries

    async def schedule_reminder(
        self,
        task_id: str,
        user_id: str,
        title: str,
        message: str,
        scheduled_time: datetime,
        channel: Optional[NotificationChannel] = None,
        priority: NotificationPriority = NotificationPriority.NORMAL,
        metadata: Optional[Dict[str, Any]] = None
    ) -> str:
        """Schedule a reminder notification.

        Args:
            task_id: ID of the task being reminded
            user_id: ID of the user receiving the reminder
            title: Title of the notification
            message: Content of the notification
            scheduled_time: When the notification should be sent
            channel: Channel to send the notification (defaults to config)
            priority: Priority of the notification
            metadata: Additional metadata

        Returns:
            Notification ID
        """
        from uuid import uuid4
        notification_id = f"notif-{uuid4()}"

        channel = channel or self.config.default_channel

        notification = ReminderNotification(
            id=notification_id,
            task_id=task_id,
            user_id=user_id,
            channel=channel,
            title=title,
            message=message,
            priority=priority,
            scheduled_time=scheduled_time,
            metadata=metadata or {}
        )

        await self._save_notification(notification)

        # Add to index
        await self._add_notification_to_index(notification_id)

        logger.info(f"Scheduled reminder notification {notification_id} for {scheduled_time}")
        return notification_id

    async def deliver_reminder_immediately(
        self,
        task_id: str,
        user_id: str,
        title: str,
        message: str,
        channel: Optional[NotificationChannel] = None,
        priority: NotificationPriority = NotificationPriority.NORMAL,
        metadata: Optional[Dict[str, Any]] = None
    ) -> str:
        """Deliver a reminder notification immediately.

        Args:
            task_id: ID of the task being reminded
            user_id: ID of the user receiving the reminder
            title: Title of the notification
            message: Content of the notification
            channel: Channel to send the notification (defaults to config)
            priority: Priority of the notification
            metadata: Additional metadata

        Returns:
            Notification ID
        """
        notification_id = await self.schedule_reminder(
            task_id=task_id,
            user_id=user_id,
            title=title,
            message=message,
            scheduled_time=datetime.utcnow(),
            channel=channel,
            priority=priority,
            metadata=metadata
        )

        # Add to send queue for immediate processing
        notification = await self.get_notification(notification_id)
        await self._notification_queue.put(notification)

        return notification_id

    async def _save_notification(self, notification: ReminderNotification):
        """Save a notification to the state store."""
        notification_data = {
            "id": notification.id,
            "task_id": notification.task_id,
            "user_id": notification.user_id,
            "channel": notification.channel.value,
            "title": notification.title,
            "message": notification.message,
            "priority": notification.priority.value,
            "scheduled_time": notification.scheduled_time.isoformat(),
            "sent_time": notification.sent_time.isoformat() if notification.sent_time else None,
            "delivered_time": notification.delivered_time.isoformat() if notification.delivered_time else None,
            "status": notification.status.value,
            "retry_count": notification.retry_count,
            "max_retries": notification.max_retries,
            "error_message": notification.error_message,
            "metadata": notification.metadata
        }

        await self.dapr_client.save_state(
            store_name="postgres-statestore",
            key=f"reminder-notification-{notification.id}",
            value=notification_data
        )

    async def _add_notification_to_index(self, notification_id: str):
        """Add a notification ID to the index."""
        index_key = "reminder-notifications-index"

        index_data = await self.dapr_client.get_state(
            store_name="postgres-statestore",
            key=index_key
        )

        if not index_data:
            index_data = {"notification_ids": []}

        if notification_id not in index_data["notification_ids"]:
            index_data["notification_ids"].append(notification_id)

        await self.dapr_client.save_state(
            store_name="postgres-statestore",
            key=index_key,
            value=index_data
        )

    async def get_notification(self, notification_id: str) -> Optional[ReminderNotification]:
        """Get a specific notification by ID."""
        try:
            notification_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=f"reminder-notification-{notification_id}"
            )

            if not notification_data:
                return None

            return self._dict_to_notification(notification_data)

        except Exception as e:
            logger.error(f"Error retrieving notification {notification_id}: {e}")
            return None

    async def get_notifications_by_user(self, user_id: str) -> List[ReminderNotification]:
        """Get all notifications for a specific user."""
        try:
            index_key = "reminder-notifications-index"
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            if not index_data:
                return []

            all_notification_ids = index_data.get("notification_ids", [])
            user_notifications = []

            for notification_id in all_notification_ids:
                notification_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=f"reminder-notification-{notification_id}"
                )

                if notification_data and notification_data.get("user_id") == user_id:
                    notification = self._dict_to_notification(notification_data)
                    user_notifications.append(notification)

            return user_notifications

        except Exception as e:
            logger.error(f"Error retrieving notifications for user {user_id}: {e}")
            return []

    async def get_notifications_by_status(self, status: NotificationStatus) -> List[ReminderNotification]:
        """Get all notifications with a specific status."""
        try:
            index_key = "reminder-notifications-index"
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            if not index_data:
                return []

            all_notification_ids = index_data.get("notification_ids", [])
            status_notifications = []

            for notification_id in all_notification_ids:
                notification_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=f"reminder-notification-{notification_id}"
                )

                if notification_data and notification_data.get("status") == status.value:
                    notification = self._dict_to_notification(notification_data)
                    status_notifications.append(notification)

            return status_notifications

        except Exception as e:
            logger.error(f"Error retrieving notifications with status {status.value}: {e}")
            return []

    async def cancel_notification(self, notification_id: str) -> bool:
        """Cancel a scheduled notification."""
        notification = await self.get_notification(notification_id)
        if not notification:
            return False

        if notification.status in [NotificationStatus.SENT, NotificationStatus.DELIVERED]:
            return False  # Already sent

        notification.status = NotificationStatus.FAILED
        notification.error_message = "Notification cancelled"
        notification.updated_at = datetime.utcnow()
        await self._save_notification(notification)

        logger.info(f"Cancelled notification {notification_id}")
        return True

    def _dict_to_notification(self, data: Dict[str, Any]) -> ReminderNotification:
        """Convert dictionary data to ReminderNotification object."""
        return ReminderNotification(
            id=data["id"],
            task_id=data["task_id"],
            user_id=data["user_id"],
            channel=NotificationChannel(data["channel"]),
            title=data["title"],
            message=data["message"],
            priority=NotificationPriority(data["priority"]),
            scheduled_time=datetime.fromisoformat(data["scheduled_time"]),
            sent_time=datetime.fromisoformat(data["sent_time"]) if data["sent_time"] else None,
            delivered_time=datetime.fromisoformat(data["delivered_time"]) if data["delivered_time"] else None,
            status=NotificationStatus(data["status"]),
            retry_count=data["retry_count"],
            max_retries=data["max_retries"],
            error_message=data["error_message"],
            metadata=data["metadata"]
        )

    async def process_reminder_request(self, reminder_data: Dict[str, Any]):
        """Process a reminder request from the scheduler.

        Args:
            reminder_data: Dictionary containing reminder information
        """
        try:
            # Extract data from the reminder request
            task_id = reminder_data.get("task_id")
            user_id = reminder_data.get("user_id")
            message = reminder_data.get("message", "Task reminder")
            priority = reminder_data.get("priority", "normal")
            channel = reminder_data.get("channel", "in_app")

            # Determine priority and channel enums
            priority_enum = NotificationPriority(priority)
            channel_enum = NotificationChannel(channel)

            # Deliver the reminder immediately
            notification_id = await self.deliver_reminder_immediately(
                task_id=task_id,
                user_id=user_id,
                title="Task Reminder",
                message=message,
                channel=channel_enum,
                priority=priority_enum
            )

            logger.info(f"Processed reminder request: {notification_id}")

        except Exception as e:
            logger.error(f"Error processing reminder request: {e}")
            raise


# Global instance for dependency injection
reminder_notification_service = ReminderNotificationService()
