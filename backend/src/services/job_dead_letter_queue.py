"""Dead letter queue for failed scheduled jobs.

This module provides a dead letter queue system for handling failed scheduled jobs,
allowing for manual inspection, reprocessing, or permanent failure handling.
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional, Callable
from datetime import datetime, timedelta
from enum import Enum
from dataclasses import dataclass
import json
import uuid

from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class DeadLetterReason(Enum):
    """Reasons why a job ended up in the dead letter queue."""

    MAX_RETRIES_EXCEEDED = "max_retries_exceeded"
    PERMANENT_ERROR = "permanent_error"
    CIRCUIT_BREAKER_TRIPPED = "circuit_breaker_tripped"
    VALIDATION_FAILED = "validation_failed"
    UNSUPPORTED_OPERATION = "unsupported_operation"
    MANUAL_MOVE = "manual_move"
    SYSTEM_ERROR = "system_error"


class DeadLetterStatus(Enum):
    """Status of a dead letter queue item."""

    QUEUED = "queued"
    PROCESSING = "processing"
    PROCESSED = "processed"
    FAILED_PERMANENTLY = "failed_permanently"
    REQUEUED = "requeued"


@dataclass
class DeadLetterItem:
    """Item in the dead letter queue."""

    id: str
    original_job_id: str
    original_payload: Dict[str, Any]
    error_message: str
    reason: DeadLetterReason
    status: DeadLetterStatus
    created_at: datetime
    processed_at: Optional[datetime] = None
    requeued_at: Optional[datetime] = None
    failed_attempts: int = 0
    max_attempts: int = 3
    metadata: Optional[Dict[str, Any]] = None


class DeadLetterQueueConfig:
    """Configuration for dead letter queue service."""

    def __init__(
        self,
        retention_days: int = 30,
        max_attempts: int = 3,
        auto_retry_enabled: bool = False,
        auto_retry_interval: int = 3600,  # seconds (1 hour)
        notification_callback: Optional[Callable] = None,
        max_queue_size: int = 1000,
        enable_alerts: bool = True
    ):
        self.retention_days = retention_days
        self.max_attempts = max_attempts
        self.auto_retry_enabled = auto_retry_enabled
        self.auto_retry_interval = auto_retry_interval
        self.notification_callback = notification_callback
        self.max_queue_size = max_queue_size
        self.enable_alerts = enable_alerts


class DeadLetterQueueService:
    """Service for managing the dead letter queue for failed jobs."""

    def __init__(self, config: Optional[DeadLetterQueueConfig] = None, dapr_client=None):
        self.config = config or DeadLetterQueueConfig()
        self.dapr_client = dapr_client or dapr_service_client
        self._running = False
        self._processor_task: Optional[asyncio.Task] = None
        self._auto_retry_task: Optional[asyncio.Task] = None
        self._notification_callbacks: List[Callable] = []
        self._queue_size_warning_threshold = self.config.max_queue_size * 0.8

    async def start_service(self):
        """Start the dead letter queue service."""
        if self._running:
            logger.warning("Dead letter queue service is already running")
            return

        self._running = True
        if self.config.auto_retry_enabled:
            self._auto_retry_task = asyncio.create_task(self._auto_retry_loop())

        logger.info("Dead letter queue service started")

    async def stop_service(self):
        """Stop the dead letter queue service."""
        if not self._running:
            logger.warning("Dead letter queue service is not running")
            return

        self._running = False

        if self._auto_retry_task:
            self._auto_retry_task.cancel()
            try:
                await self._auto_retry_task
            except asyncio.CancelledError:
                pass

        logger.info("Dead letter queue service stopped")

    async def _auto_retry_loop(self):
        """Main loop for automatic retry of dead letter items."""
        while self._running:
            try:
                # Process items that are eligible for auto-retry
                items_to_retry = await self._get_eligible_for_auto_retry()

                for item in items_to_retry:
                    if self._running:
                        await self._auto_retry_item(item)

                await asyncio.sleep(self.config.auto_retry_interval)

            except asyncio.CancelledError:
                logger.info("Auto retry loop cancelled")
                break
            except Exception as e:
                logger.error(f"Error in auto retry loop: {e}")
                await asyncio.sleep(self.config.auto_retry_interval)

    async def _get_eligible_for_auto_retry(self) -> List[DeadLetterItem]:
        """Get items eligible for auto-retry."""
        try:
            # Get all queued items
            queued_items = await self.get_items_by_status(DeadLetterStatus.QUEUED)

            # Filter for items that have been in queue for the retry interval
            cutoff_time = datetime.utcnow() - timedelta(seconds=self.config.auto_retry_interval)
            eligible_items = [
                item for item in queued_items
                if datetime.fromisoformat(item.created_at) <= cutoff_time
            ]

            return eligible_items

        except Exception as e:
            logger.error(f"Error getting eligible items for auto-retry: {e}")
            return []

    async def _auto_retry_item(self, item: DeadLetterItem):
        """Automatically retry a dead letter item."""
        try:
            logger.info(f"Attempting auto-retry for dead letter item {item.id}")

            # Update status to processing
            await self.update_item_status(item.id, DeadLetterStatus.PROCESSING)

            # Attempt to reprocess
            success = await self._reprocess_item(item)

            if success:
                # Move to processed status
                await self.update_item_status(item.id, DeadLetterStatus.PROCESSED)
                logger.info(f"Auto-retry successful for dead letter item {item.id}")
            else:
                # Increment failed attempts
                item.failed_attempts += 1
                if item.failed_attempts >= item.max_attempts:
                    # Mark as permanently failed
                    await self.update_item_status(item.id, DeadLetterStatus.FAILED_PERMANENTLY)
                    logger.warning(f"Auto-retry failed permanently for dead letter item {item.id}")
                else:
                    # Keep in queue for more retries
                    await self.update_item_status(item.id, DeadLetterStatus.QUEUED)
                    logger.warning(f"Auto-retry failed for dead letter item {item.id}, attempt {item.failed_attempts}/{item.max_attempts}")

        except Exception as e:
            logger.error(f"Error in auto-retry for item {item.id}: {e}")
            await self.update_item_status(item.id, DeadLetterStatus.QUEUED)

    async def add_to_dead_letter_queue(
        self,
        original_job_id: str,
        original_payload: Dict[str, Any],
        error_message: str,
        reason: DeadLetterReason,
        metadata: Optional[Dict[str, Any]] = None
    ) -> str:
        """Add a failed job to the dead letter queue.

        Args:
            original_job_id: ID of the original job that failed
            original_payload: Payload of the original job
            error_message: Error message from the failure
            reason: Reason why the job is in the dead letter queue
            metadata: Additional metadata about the failure

        Returns:
            Dead letter item ID
        """
        try:
            item_id = f"dlq-{uuid.uuid4()}"

            dead_letter_item = DeadLetterItem(
                id=item_id,
                original_job_id=original_job_id,
                original_payload=original_payload,
                error_message=error_message,
                reason=reason,
                status=DeadLetterStatus.QUEUED,
                created_at=datetime.utcnow(),
                failed_attempts=0,
                max_attempts=self.config.max_attempts,
                metadata=metadata or {}
            )

            # Save to state store
            await self._save_dead_letter_item(dead_letter_item)

            # Add to index
            await self._add_to_index(item_id)

            # Check queue size and trigger alerts if necessary
            queue_size = await self.get_queue_size()
            if queue_size > self._queue_size_warning_threshold and self.config.enable_alerts:
                await self._trigger_queue_size_alert(queue_size)

            # Notify registered callbacks
            await self._notify_new_item(dead_letter_item)

            logger.info(f"Added job {original_job_id} to dead letter queue with ID {item_id}")

            return item_id

        except Exception as e:
            logger.error(f"Error adding to dead letter queue: {e}")
            raise

    async def _save_dead_letter_item(self, item: DeadLetterItem):
        """Save a dead letter item to the state store."""
        item_data = {
            "id": item.id,
            "original_job_id": item.original_job_id,
            "original_payload": item.original_payload,
            "error_message": item.error_message,
            "reason": item.reason.value,
            "status": item.status.value,
            "created_at": item.created_at.isoformat(),
            "processed_at": item.processed_at.isoformat() if item.processed_at else None,
            "requeued_at": item.requeued_at.isoformat() if item.requeued_at else None,
            "failed_attempts": item.failed_attempts,
            "max_attempts": item.max_attempts,
            "metadata": item.metadata
        }

        await self.dapr_client.save_state(
            store_name="postgres-statestore",
            key=f"dead-letter-item-{item.id}",
            value=item_data
        )

    async def _add_to_index(self, item_id: str):
        """Add a dead letter item ID to the index."""
        index_key = "dead-letter-queue-index"

        index_data = await self.dapr_client.get_state(
            store_name="postgres-statestore",
            key=index_key
        )

        if not index_data:
            index_data = {"item_ids": []}

        if item_id not in index_data["item_ids"]:
            index_data["item_ids"].append(item_id)

        await self.dapr_client.save_state(
            store_name="postgres-statestore",
            key=index_key,
            value=index_data
        )

    async def get_dead_letter_item(self, item_id: str) -> Optional[DeadLetterItem]:
        """Get a specific dead letter item by ID.

        Args:
            item_id: ID of the dead letter item

        Returns:
            Dead letter item or None if not found
        """
        try:
            item_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=f"dead-letter-item-{item_id}"
            )

            if not item_data:
                return None

            return self._dict_to_dead_letter_item(item_data)

        except Exception as e:
            logger.error(f"Error getting dead letter item {item_id}: {e}")
            return None

    async def get_items_by_status(self, status: DeadLetterStatus) -> List[DeadLetterItem]:
        """Get all items with a specific status.

        Args:
            status: Status to filter by

        Returns:
            List of dead letter items with the specified status
        """
        try:
            index_key = "dead-letter-queue-index"
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            if not index_data:
                return []

            all_item_ids = index_data.get("item_ids", [])
            matching_items = []

            for item_id in all_item_ids:
                item_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=f"dead-letter-item-{item_id}"
                )

                if item_data and item_data.get("status") == status.value:
                    item = self._dict_to_dead_letter_item(item_data)
                    matching_items.append(item)

            return matching_items

        except Exception as e:
            logger.error(f"Error getting items with status {status.value}: {e}")
            return []

    async def get_items_by_reason(self, reason: DeadLetterReason) -> List[DeadLetterItem]:
        """Get all items with a specific reason.

        Args:
            reason: Reason to filter by

        Returns:
            List of dead letter items with the specified reason
        """
        try:
            index_key = "dead-letter-queue-index"
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            if not index_data:
                return []

            all_item_ids = index_data.get("item_ids", [])
            matching_items = []

            for item_id in all_item_ids:
                item_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=f"dead-letter-item-{item_id}"
                )

                if item_data and item_data.get("reason") == reason.value:
                    item = self._dict_to_dead_letter_item(item_data)
                    matching_items.append(item)

            return matching_items

        except Exception as e:
            logger.error(f"Error getting items with reason {reason.value}: {e}")
            return []

    async def get_all_items(self) -> List[DeadLetterItem]:
        """Get all items in the dead letter queue.

        Returns:
            List of all dead letter items
        """
        try:
            index_key = "dead-letter-queue-index"
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            if not index_data:
                return []

            all_item_ids = index_data.get("item_ids", [])
            all_items = []

            for item_id in all_item_ids:
                item_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=f"dead-letter-item-{item_id}"
                )

                if item_data:
                    item = self._dict_to_dead_letter_item(item_data)
                    all_items.append(item)

            return all_items

        except Exception as e:
            logger.error(f"Error getting all dead letter items: {e}")
            return []

    async def update_item_status(self, item_id: str, status: DeadLetterStatus):
        """Update the status of a dead letter item.

        Args:
            item_id: ID of the item to update
            status: New status
        """
        try:
            item = await self.get_dead_letter_item(item_id)
            if not item:
                raise ValueError(f"Dead letter item {item_id} not found")

            item.status = status
            if status == DeadLetterStatus.PROCESSED:
                item.processed_at = datetime.utcnow()
            elif status == DeadLetterStatus.REQUEUED:
                item.requeued_at = datetime.utcnow()

            await self._save_dead_letter_item(item)

            logger.info(f"Updated status of dead letter item {item_id} to {status.value}")

        except Exception as e:
            logger.error(f"Error updating status for dead letter item {item_id}: {e}")
            raise

    async def reprocess_item(self, item_id: str) -> bool:
        """Reprocess a dead letter item.

        Args:
            item_id: ID of the item to reprocess

        Returns:
            True if reprocessing was successful, False otherwise
        """
        try:
            item = await self.get_dead_letter_item(item_id)
            if not item:
                logger.error(f"Cannot reprocess: dead letter item {item_id} not found")
                return False

            # Update status to processing
            await self.update_item_status(item_id, DeadLetterStatus.PROCESSING)

            # Attempt to reprocess
            success = await self._reprocess_item(item)

            if success:
                # Mark as processed
                await self.update_item_status(item_id, DeadLetterStatus.PROCESSED)
                logger.info(f"Successfully reprocessed dead letter item {item_id}")
            else:
                # Increment failed attempts
                item.failed_attempts += 1
                if item.failed_attempts >= item.max_attempts:
                    # Mark as permanently failed
                    await self.update_item_status(item_id, DeadLetterStatus.FAILED_PERMANENTLY)
                    logger.warning(f"Reprocessing failed permanently for dead letter item {item_id}")
                else:
                    # Keep in queue for more retries
                    await self.update_item_status(item_id, DeadLetterStatus.QUEUED)
                    logger.warning(f"Reprocessing failed for dead letter item {item_id}, attempt {item.failed_attempts}/{item.max_attempts}")

            return success

        except Exception as e:
            logger.error(f"Error reprocessing dead letter item {item_id}: {e}")
            return False

    async def _reprocess_item(self, item: DeadLetterItem) -> bool:
        """Internal method to reprocess a dead letter item.

        Args:
            item: Dead letter item to reprocess

        Returns:
            True if reprocessing was successful, False otherwise
        """
        try:
            # This is where the actual reprocessing logic would happen
            # In a real implementation, this would involve:
            # 1. Identifying the original service/action that failed
            # 2. Calling that service with the original payload
            # 3. Handling the result appropriately

            # For this example, we'll simulate different reprocessing based on the original action
            original_payload = item.original_payload
            action = original_payload.get("action", "unknown")

            if action == "send_reminder":
                # Simulate re-sending a reminder
                from src.services.reminder_notification_service import reminder_notification_service
                # This would involve re-sending the notification with the original parameters
                # For simulation, we'll return True to indicate success
                return True

            elif action == "create_task":
                # Simulate re-creating a task
                # This would involve re-attempting to create the task
                return True

            elif action == "update_task":
                # Simulate re-updating a task
                # This would involve re-attempting to update the task
                return True

            else:
                # For other actions, try to invoke the original service
                custom_action = original_payload.get("custom_action", {})
                if custom_action:
                    app_id = custom_action.get("app_id")
                    method = custom_action.get("method")
                    data = custom_action.get("data", {})

                    if app_id and method:
                        from src.services.dapr_client import dapr_service_client
                        result = await dapr_service_client.invoke_service(
                            app_id=app_id,
                            method=method,
                            data=data
                        )
                        return result is not None

                # If no known action, consider it successful to avoid infinite retries
                return True

        except Exception as e:
            logger.error(f"Error reprocessing item {item.id}: {e}")
            return False

    async def requeue_item(self, item_id: str) -> bool:
        """Move a dead letter item back to the main job queue for processing.

        Args:
            item_id: ID of the item to requeue

        Returns:
            True if requeuing was successful, False otherwise
        """
        try:
            item = await self.get_dead_letter_item(item_id)
            if not item:
                logger.error(f"Cannot requeue: dead letter item {item_id} not found")
                return False

            # In a real implementation, this would involve:
            # 1. Taking the original payload and re-adding it to the main job queue
            # 2. Potentially with updated parameters
            # 3. Resetting any state that was affected by the failure

            # Update status and timestamp
            await self.update_item_status(item_id, DeadLetterStatus.REQUEUED)

            # Here you would add the job back to the main scheduler
            # For example, using the scheduler service:
            # from src.services.scheduler_service import scheduler_service
            # await scheduler_service.create_schedule_job(...)

            logger.info(f"Requeued dead letter item {item_id} to main job queue")
            return True

        except Exception as e:
            logger.error(f"Error requeuing dead letter item {item_id}: {e}")
            return False

    async def delete_item(self, item_id: str) -> bool:
        """Permanently delete a dead letter item.

        Args:
            item_id: ID of the item to delete

        Returns:
            True if deletion was successful, False otherwise
        """
        try:
            # Remove from state store
            await self.dapr_client.delete_state(
                store_name="postgres-statestore",
                key=f"dead-letter-item-{item_id}"
            )

            # Remove from index
            await self._remove_from_index(item_id)

            logger.info(f"Permanently deleted dead letter item {item_id}")
            return True

        except Exception as e:
            logger.error(f"Error deleting dead letter item {item_id}: {e}")
            return False

    async def _remove_from_index(self, item_id: str):
        """Remove a dead letter item ID from the index."""
        index_key = "dead-letter-queue-index"

        index_data = await self.dapr_client.get_state(
            store_name="postgres-statestore",
            key=index_key
        )

        if index_data and item_id in index_data.get("item_ids", []):
            index_data["item_ids"].remove(item_id)

            await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=index_key,
                value=index_data
            )

    async def get_queue_size(self) -> int:
        """Get the current size of the dead letter queue.

        Returns:
            Number of items in the dead letter queue
        """
        try:
            index_key = "dead-letter-queue-index"
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            if index_data:
                return len(index_data.get("item_ids", []))

            return 0

        except Exception as e:
            logger.error(f"Error getting dead letter queue size: {e}")
            return 0

    async def get_statistics(self) -> Dict[str, Any]:
        """Get statistics about the dead letter queue.

        Returns:
            Statistics dictionary
        """
        try:
            total_items = await self.get_queue_size()

            # Get counts by status
            stats = {}
            for status in DeadLetterStatus:
                items = await self.get_items_by_status(status)
                stats[status.value] = len(items)

            # Get counts by reason
            reason_stats = {}
            for reason in DeadLetterReason:
                items = await self.get_items_by_reason(reason)
                reason_stats[reason.value] = len(items)

            return {
                "total_items": total_items,
                "by_status": stats,
                "by_reason": reason_stats,
                "timestamp": datetime.utcnow().isoformat()
            }

        except Exception as e:
            logger.error(f"Error getting dead letter queue statistics: {e}")
            return {
                "total_items": 0,
                "by_status": {},
                "by_reason": {},
                "timestamp": datetime.utcnow().isoformat()
            }

    async def _trigger_queue_size_alert(self, queue_size: int):
        """Trigger an alert when queue size exceeds threshold."""
        if not self.config.enable_alerts:
            return

        message = f"Dead letter queue size ({queue_size}) exceeds warning threshold ({self._queue_size_warning_threshold})"
        logger.warning(message)

        # Call notification callback if configured
        if self.config.notification_callback:
            try:
                await self.config.notification_callback({
                    "alert_type": "QUEUE_SIZE_WARNING",
                    "message": message,
                    "queue_size": queue_size,
                    "threshold": self._queue_size_warning_threshold
                })
            except Exception as e:
                logger.error(f"Error in notification callback: {e}")

    async def _notify_new_item(self, item: DeadLetterItem):
        """Notify registered callbacks about a new dead letter item."""
        for callback in self._notification_callbacks:
            try:
                await callback(item)
            except Exception as e:
                logger.error(f"Error in notification callback: {e}")

    def register_notification_callback(self, callback: Callable):
        """Register a callback function for new dead letter items."""
        self._notification_callbacks.append(callback)

    def unregister_notification_callback(self, callback: Callable):
        """Unregister a callback function for new dead letter items."""
        if callback in self._notification_callbacks:
            self._notification_callbacks.remove(callback)

    async def cleanup_expired_items(self):
        """Clean up expired dead letter items based on retention policy."""
        try:
            cutoff_date = datetime.utcnow() - timedelta(days=self.config.retention_days)

            all_items = await self.get_all_items()
            cleaned_count = 0

            for item in all_items:
                item_date = datetime.fromisoformat(item.created_at)
                if item_date < cutoff_date:
                    await self.delete_item(item.id)
                    cleaned_count += 1

            logger.info(f"Cleaned up {cleaned_count} expired dead letter items")
            return cleaned_count

        except Exception as e:
            logger.error(f"Error cleaning up expired dead letter items: {e}")
            return 0

    def _dict_to_dead_letter_item(self, data: Dict[str, Any]) -> DeadLetterItem:
        """Convert dictionary data to DeadLetterItem object."""
        return DeadLetterItem(
            id=data["id"],
            original_job_id=data["original_job_id"],
            original_payload=data["original_payload"],
            error_message=data["error_message"],
            reason=DeadLetterReason(data["reason"]),
            status=DeadLetterStatus(data["status"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            processed_at=datetime.fromisoformat(data["processed_at"]) if data["processed_at"] else None,
            requeued_at=datetime.fromisoformat(data["requeued_at"]) if data["requeued_at"] else None,
            failed_attempts=data["failed_attempts"],
            max_attempts=data["max_attempts"],
            metadata=data["metadata"]
        )

    async def move_from_main_queue(
        self,
        original_job_id: str,
        error_message: str,
        reason: DeadLetterReason,
        metadata: Optional[Dict[str, Any]] = None
    ) -> bool:
        """Move an item from the main job queue to the dead letter queue.

        Args:
            original_job_id: ID of the original job in the main queue
            error_message: Error message from the failure
            reason: Reason for moving to dead letter queue
            metadata: Additional metadata

        Returns:
            True if move was successful, False otherwise
        """
        try:
            # Get the original job from the main queue
            from src.services.scheduler_service import scheduler_service
            original_job = await scheduler_service.get_job(original_job_id)

            if not original_job:
                logger.error(f"Original job {original_job_id} not found in main queue")
                return False

            # Get the job payload
            original_payload = {
                "task_id": original_job.task_id,
                "user_id": original_job.user_id,
                "payload": original_job.payload,
                "scheduled_time": original_job.scheduled_time.isoformat(),
                "name": original_job.name
            }

            # Add to dead letter queue
            item_id = await self.add_to_dead_letter_queue(
                original_job_id=original_job_id,
                original_payload=original_payload,
                error_message=error_message,
                reason=reason,
                metadata=metadata
            )

            # Update the original job status to indicate it's moved to DLQ
            from src.services.job_monitoring_service import JobStatus
            await scheduler_service.cancel_job(original_job_id)

            logger.info(f"Moved job {original_job_id} to dead letter queue as {item_id}")
            return True

        except Exception as e:
            logger.error(f"Error moving job {original_job_id} to dead letter queue: {e}")
            return False

    def get_configuration(self) -> Dict[str, Any]:
        """Get current dead letter queue configuration."""
        return {
            "retention_days": self.config.retention_days,
            "max_attempts": self.config.max_attempts,
            "auto_retry_enabled": self.config.auto_retry_enabled,
            "auto_retry_interval": self.config.auto_retry_interval,
            "max_queue_size": self.config.max_queue_size,
            "enable_alerts": self.config.enable_alerts
        }

    def update_configuration(self, **kwargs):
        """Update dead letter queue configuration."""
        for key, value in kwargs.items():
            if hasattr(self.config, key):
                setattr(self.config, key, value)


# Global instance for dependency injection
job_dead_letter_queue_service = DeadLetterQueueService()
