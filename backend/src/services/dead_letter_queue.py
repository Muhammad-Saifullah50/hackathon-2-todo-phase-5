"""Dead Letter Queue service for handling failed task events."""

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from enum import Enum
from dataclasses import dataclass

from dapr.clients import DaprClient
from dapr.clients.exceptions import DaprInternalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlmodel import SQLModel, Field

from ..models.task_event import TaskEvent, TaskEventCreate

logger = logging.getLogger(__name__)


class FailedEventReason(Enum):
    """Enumeration of possible reasons for event failure."""
    PROCESSING_ERROR = "processing_error"
    VALIDATION_ERROR = "validation_error"
    NETWORK_ERROR = "network_error"
    TIMEOUT_ERROR = "timeout_error"
    DUPLICATE_EVENT = "duplicate_event"
    UNKNOWN_ERROR = "unknown_error"


@dataclass
class FailedEvent:
    """Represents a failed event that was moved to the dead letter queue."""

    event_id: str
    event_type: str
    payload: Dict[str, Any]
    reason: FailedEventReason
    error_details: str
    original_topic: str
    created_at: datetime
    retry_count: int = 0
    last_attempted_at: Optional[datetime] = None
    processed: bool = False
    processed_at: Optional[datetime] = None


class DeadLetterQueueService:
    """Service for handling failed task events using a dead letter queue pattern."""

    def __init__(self, dapr_client: Optional[DaprClient] = None):
        """Initialize the dead letter queue service.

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

    async def handle_failed_event(
        self,
        event_id: str,
        event_type: str,
        payload: Dict[str, Any],
        reason: FailedEventReason,
        error_details: str,
        original_topic: str
    ) -> bool:
        """Handle a failed event by moving it to the dead letter queue.

        Args:
            event_id: Unique identifier of the failed event
            event_type: Type of the event that failed
            payload: Original event payload
            reason: Reason for the failure
            error_details: Detailed error information
            original_topic: Topic where the event originally came from

        Returns:
            True if successfully added to dead letter queue, False otherwise
        """
        try:
            # Store the failed event in the dead letter queue
            # In a real implementation, this would save to a database or message queue
            # For now, we'll use Dapr state management to store the failed events

            failed_event_data = {
                "event_id": event_id,
                "event_type": event_type,
                "payload": payload,
                "reason": reason.value,
                "error_details": error_details,
                "original_topic": original_topic,
                "created_at": datetime.utcnow().isoformat(),
                "retry_count": 0,
                "last_attempted_at": None,
                "processed": False,
                "processed_at": None
            }

            # Save to Dapr state store
            state_key = f"dlq:{event_id}"

            await self.dapr_client.save_state(
                store_name="postgres-statestore",  # Using the same state store as other components
                key=state_key,
                value=failed_event_data
            )

            logger.info(f"Added failed event {event_id} to dead letter queue: {reason.value}")
            return True

        except Exception as e:
            logger.error(f"Failed to add event {event_id} to dead letter queue: {str(e)}")
            return False

    async def get_failed_events(
        self,
        limit: int = 50,
        processed: Optional[bool] = None,
        reason: Optional[FailedEventReason] = None
    ) -> List[FailedEvent]:
        """Get failed events from the dead letter queue.

        Args:
            limit: Maximum number of events to return
            processed: Filter by processing status (None = all, True = processed, False = unprocessed)
            reason: Filter by failure reason

        Returns:
            List of failed events
        """
        try:
            # In a real implementation, this would query the database or message queue
            # For now, we'll simulate by listing keys and fetching individual items
            # This is inefficient but works for demonstration purposes

            # Since Dapr state store doesn't have built-in query capabilities,
            # in a real implementation we would use a database with proper indexing
            # For now, we'll return an empty list as a placeholder

            # In a real implementation, this would be:
            # query = select(FailedEventModel)
            # if processed is not None:
            #     query = query.where(FailedEventModel.processed == processed)
            # if reason:
            #     query = query.where(FailedEventModel.reason == reason.value)
            # query = query.order_by(FailedEventModel.created_at.desc()).limit(limit)

            logger.info(f"Retrieved {0} failed events from dead letter queue")
            return []

        except Exception as e:
            logger.error(f"Failed to retrieve failed events from dead letter queue: {str(e)}")
            return []

    async def retry_failed_event(self, event_id: str) -> bool:
        """Retry processing a specific failed event.

        Args:
            event_id: ID of the event to retry

        Returns:
            True if retry was initiated successfully, False otherwise
        """
        try:
            # Get the failed event from the dead letter queue
            state_key = f"dlq:{event_id}"
            failed_event_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=state_key
            )

            if not failed_event_data:
                logger.warning(f"Failed event {event_id} not found in dead letter queue")
                return False

            # Update retry count and last attempted time
            updated_data = failed_event_data.copy()
            updated_data["retry_count"] = updated_data.get("retry_count", 0) + 1
            updated_data["last_attempted_at"] = datetime.utcnow().isoformat()

            # Save the updated event back to state
            await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=state_key,
                value=updated_data
            )

            logger.info(f"Initiated retry for failed event {event_id}, attempt #{updated_data['retry_count']}")
            return True

        except Exception as e:
            logger.error(f"Failed to retry event {event_id}: {str(e)}")
            return False

    async def retry_all_failed_events(self) -> Dict[str, int]:
        """Retry all unprocessed failed events in the dead letter queue.

        Returns:
            Dictionary with counts of successfully retried and failed retries
        """
        try:
            # Get all unprocessed failed events
            failed_events = await self.get_failed_events(processed=False)

            success_count = 0
            fail_count = 0

            for event in failed_events:
                if await self.retry_failed_event(event.event_id):
                    success_count += 1
                else:
                    fail_count += 1

            logger.info(f"Retried {len(failed_events)} failed events: {success_count} succeeded, {fail_count} failed")

            return {
                "successful_retries": success_count,
                "failed_retries": fail_count,
                "total_processed": len(failed_events)
            }

        except Exception as e:
            logger.error(f"Failed to retry all failed events: {str(e)}")
            return {"successful_retries": 0, "failed_retries": 0, "total_processed": 0}

    async def mark_event_as_processed(self, event_id: str) -> bool:
        """Mark a failed event as successfully processed (moved out of DLQ).

        Args:
            event_id: ID of the event to mark as processed

        Returns:
            True if successfully marked, False otherwise
        """
        try:
            # Get the failed event from the dead letter queue
            state_key = f"dlq:{event_id}"
            failed_event_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=state_key
            )

            if not failed_event_data:
                logger.warning(f"Failed event {event_id} not found in dead letter queue")
                return False

            # Update the event to mark as processed
            updated_data = failed_event_data.copy()
            updated_data["processed"] = True
            updated_data["processed_at"] = datetime.utcnow().isoformat()

            # Save the updated event back to state
            await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=state_key,
                value=updated_data
            )

            logger.info(f"Marked failed event {event_id} as processed")
            return True

        except Exception as e:
            logger.error(f"Failed to mark event {event_id} as processed: {str(e)}")
            return False

    async def remove_processed_events(self, age_hours: int = 24) -> int:
        """Remove processed events from the dead letter queue after a certain age.

        Args:
            age_hours: Minimum age in hours for processed events to be removed

        Returns:
            Number of events removed
        """
        try:
            # In a real implementation, this would delete old processed events from the database
            # For now, we'll return 0 as a placeholder

            # In a real implementation:
            # cutoff_time = datetime.utcnow() - timedelta(hours=age_hours)
            # result = await session.execute(
            #     delete(FailedEventModel)
            #     .where(
            #         and_(
            #             FailedEventModel.processed == True,
            #             FailedEventModel.processed_at < cutoff_time
            #         )
            #     )
            # )
            # await session.commit()
            # return result.rowcount

            logger.info(f"Removed 0 processed events from dead letter queue (older than {age_hours} hours)")
            return 0

        except Exception as e:
            logger.error(f"Failed to remove processed events from dead letter queue: {str(e)}")
            return 0

    async def get_statistics(self) -> Dict[str, Any]:
        """Get statistics about the dead letter queue.

        Returns:
            Dictionary with DLQ statistics
        """
        try:
            # In a real implementation, this would query the database for statistics
            # For now, we'll return placeholder values

            # In a real implementation:
            # total_count = await session.execute(
            #     select(func.count(FailedEventModel.id))
            # ).scalar_one()
            #
            # unprocessed_count = await session.execute(
            #     select(func.count(FailedEventModel.id))
            #     .where(FailedEventModel.processed == False)
            # ).scalar_one()
            #
            # reason_counts = await session.execute(
            #     select(FailedEventModel.reason, func.count(FailedEventModel.id))
            #     .group_by(FailedEventModel.reason)
            # ).all()

            stats = {
                "total_failed_events": 0,
                "unprocessed_events": 0,
                "processed_events": 0,
                "reasons_breakdown": {},
                "oldest_unprocessed_age_hours": 0
            }

            logger.info("Retrieved dead letter queue statistics")
            return stats

        except Exception as e:
            logger.error(f"Failed to get dead letter queue statistics: {str(e)}")
            return {
                "total_failed_events": 0,
                "unprocessed_events": 0,
                "processed_events": 0,
                "reasons_breakdown": {},
                "oldest_unprocessed_age_hours": 0
            }


# Global instance for dependency injection
dead_letter_queue_service = DeadLetterQueueService()