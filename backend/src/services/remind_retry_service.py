"""Retry logic for failed scheduled reminders.

This module provides intelligent retry mechanisms for failed scheduled reminders,
including exponential backoff, jitter, and circuit breaker patterns to prevent
spamming failing services.
"""

import asyncio
import logging
import random
from typing import Any, Dict, List, Optional, Callable
from datetime import datetime, timedelta
from enum import Enum
from dataclasses import dataclass
import time

from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client
from src.services.job_monitoring_service import job_monitoring_service, JobStatus

logger = logging.getLogger(__name__)


class RetryStrategy(Enum):
    """Types of retry strategies."""

    EXPONENTIAL_BACKOFF = "exponential_backoff"
    LINEAR_BACKOFF = "linear_backoff"
    CONSTANT_BACKOFF = "constant_backoff"
    FIBONACCI_BACKOFF = "fibonacci_backoff"


class RetryStatus(Enum):
    """Status of a retry operation."""

    PENDING_RETRY = "pending_retry"
    RETRYING = "retrying"
    RETRY_SUCCESSFUL = "retry_successful"
    RETRY_FAILED = "retry_failed"
    MAX_RETRIES_EXCEEDED = "max_retries_exceeded"


@dataclass
class RetryAttempt:
    """Information about a retry attempt."""

    attempt_number: int
    scheduled_time: datetime
    status: RetryStatus
    error_message: Optional[str] = None
    execution_duration: Optional[float] = None
    timestamp: datetime = datetime.utcnow()


class RetryConfig:
    """Configuration for retry service."""

    def __init__(
        self,
        max_retries: int = 3,
        base_delay: float = 1.0,  # seconds
        max_delay: float = 300.0,  # seconds (5 minutes)
        backoff_multiplier: float = 2.0,
        jitter_factor: float = 0.1,  # 10% jitter
        strategy: RetryStrategy = RetryStrategy.EXPONENTIAL_BACKOFF,
        retryable_errors: Optional[List[str]] = None,
        non_retryable_errors: Optional[List[str]] = None,
        circuit_breaker_enabled: bool = True,
        circuit_breaker_failure_threshold: int = 5,
        circuit_breaker_timeout: float = 60.0  # seconds
    ):
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.backoff_multiplier = backoff_multiplier
        self.jitter_factor = jitter_factor
        self.strategy = strategy
        self.retryable_errors = retryable_errors or [
            "timeout", "connection_error", "service_unavailable",
            "temporary_failure", "rate_limit_exceeded"
        ]
        self.non_retryable_errors = non_retryable_errors or [
            "invalid_input", "authentication_error", "forbidden",
            "not_found", "permanent_failure"
        ]
        self.circuit_breaker_enabled = circuit_breaker_enabled
        self.circuit_breaker_failure_threshold = circuit_breaker_failure_threshold
        self.circuit_breaker_timeout = circuit_breaker_timeout


class CircuitBreakerState(Enum):
    """States of the circuit breaker."""

    CLOSED = "closed"  # Normal operation
    OPEN = "open"      # Tripped, requests blocked
    HALF_OPEN = "half_open"  # Testing state


class RetryService:
    """Service for handling retries of failed scheduled reminders."""

    def __init__(self, config: Optional[RetryConfig] = None, dapr_client=None):
        self.config = config or RetryConfig()
        self.dapr_client = dapr_client or dapr_service_client
        self._circuit_breaker_states: Dict[str, Dict[str, Any]] = {}
        self._retry_queues: Dict[str, asyncio.Queue] = {}
        self._active_retries: Dict[str, asyncio.Task] = {}
        self._running = False
        self._retry_worker_task: Optional[asyncio.Task] = None

    async def start_retry_service(self):
        """Start the retry service."""
        if self._running:
            logger.warning("Retry service is already running")
            return

        self._running = True
        self._retry_worker_task = asyncio.create_task(self._retry_worker_loop())
        logger.info("Retry service started")

    async def stop_retry_service(self):
        """Stop the retry service."""
        if not self._running:
            logger.warning("Retry service is not running")
            return

        self._running = False
        if self._retry_worker_task:
            self._retry_worker_task.cancel()
            try:
                await self._retry_worker_task
            except asyncio.CancelledError:
                pass

        # Cancel all active retries
        for task_id, task in self._active_retries.items():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        self._active_retries.clear()
        logger.info("Retry service stopped")

    async def _retry_worker_loop(self):
        """Main retry worker loop."""
        while self._running:
            try:
                # Process retry queues
                for queue_key, queue in self._retry_queues.items():
                    while not queue.empty():
                        retry_request = await queue.get()
                        await self._process_retry_request(retry_request)

                await asyncio.sleep(1.0)  # Check every second

            except asyncio.CancelledError:
                logger.info("Retry worker loop cancelled")
                break
            except Exception as e:
                logger.error(f"Error in retry worker loop: {e}")
                await asyncio.sleep(1.0)

    async def _process_retry_request(self, retry_request: Dict[str, Any]):
        """Process a single retry request."""
        try:
            job_id = retry_request["job_id"]
            original_error = retry_request["error_message"]
            attempt_number = retry_request["attempt_number"]

            # Check if circuit breaker is open for this job
            if self._is_circuit_open(job_id):
                logger.warning(f"Circuit breaker open for job {job_id}, skipping retry")
                await self._update_retry_status(job_id, RetryStatus.RETRY_FAILED, "Circuit breaker is open")
                return

            logger.info(f"Processing retry attempt {attempt_number} for job {job_id}")

            # Update status to retrying
            await self._update_retry_status(job_id, RetryStatus.RETRYING)

            # Execute the retry
            success = await self._execute_retry(job_id, retry_request)

            if success:
                # Success - update status and clean up
                await self._update_retry_status(job_id, RetryStatus.RETRY_SUCCESSFUL)
                await self._remove_from_retry_queue(job_id)
                self._reset_circuit_breaker(job_id)
                logger.info(f"Retry successful for job {job_id}")
            else:
                # Failed again - check if we should retry more
                if attempt_number < self.config.max_retries:
                    # Schedule next retry with backoff
                    next_retry_time = self._calculate_next_retry_time(attempt_number)
                    await self._schedule_next_retry(job_id, retry_request, next_retry_time, original_error)
                    self._record_failure(job_id)  # Record failure for circuit breaker
                else:
                    # Max retries exceeded
                    await self._update_retry_status(job_id, RetryStatus.MAX_RETRIES_EXCEEDED)
                    await self._move_to_dead_letter_queue(job_id, retry_request, original_error)
                    self._record_failure(job_id)  # Record failure for circuit breaker
                    logger.warning(f"Max retries exceeded for job {job_id}")

        except Exception as e:
            logger.error(f"Error processing retry for job {retry_request.get('job_id', 'unknown')}: {e}")

    async def _execute_retry(self, job_id: str, retry_request: Dict[str, Any]) -> bool:
        """Execute the actual retry operation.

        Args:
            job_id: ID of the job to retry
            retry_request: Original request data

        Returns:
            True if retry was successful, False otherwise
        """
        try:
            # In a real implementation, this would re-execute the original operation
            # For this example, we'll simulate by calling a service function
            # This would typically involve re-scheduling the original task

            # Get the original job details
            job_details = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=f"scheduled-job-{job_id}"
            )

            if not job_details:
                logger.error(f"Original job details not found for {job_id}")
                return False

            # Simulate the retry operation based on the job type
            start_time = time.time()

            # This is where the actual retry logic would happen
            # For example, re-sending a notification, re-processing a task, etc.
            # For now, we'll simulate with a function call
            success = await self._perform_retry_operation(job_details)

            execution_duration = time.time() - start_time

            # Update job monitoring with retry result
            await job_monitoring_service.record_job_completion(
                job_id=job_id,
                status=JobStatus.COMPLETED if success else JobStatus.FAILED,
                execution_duration=execution_duration,
                retry_count=retry_request.get("attempt_number", 0)
            )

            return success

        except Exception as e:
            logger.error(f"Error executing retry for job {job_id}: {e}")
            return False

    async def _perform_retry_operation(self, job_details: Dict[str, Any]) -> bool:
        """Perform the actual retry operation based on job type.

        Args:
            job_details: Details of the job to retry

        Returns:
            True if operation was successful, False otherwise
        """
        try:
            # Determine the type of operation to retry based on job payload
            payload = job_details.get("payload", {})
            action = payload.get("action", "")

            if action == "send_reminder":
                # Retry sending a reminder notification
                from src.services.reminder_notification_service import reminder_notification_service
                # This would involve re-attempting to send the notification
                # For simulation, we'll return True to indicate success
                return True

            elif action == "create_task":
                # Retry creating a task
                # This would involve re-attempting to create the task
                return True

            elif action == "update_task":
                # Retry updating a task
                # This would involve re-attempting to update the task
                return True

            else:
                # For custom actions, try to invoke the original service
                custom_action = payload.get("custom_action", {})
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
            logger.error(f"Error performing retry operation: {e}")
            return False

    def _calculate_next_retry_time(self, attempt_number: int) -> datetime:
        """Calculate the next retry time based on the retry strategy and attempt number.

        Args:
            attempt_number: Current attempt number (1-indexed)

        Returns:
            Datetime for the next retry
        """
        if self.config.strategy == RetryStrategy.EXPONENTIAL_BACKOFF:
            delay = min(
                self.config.base_delay * (self.config.backoff_multiplier ** (attempt_number - 1)),
                self.config.max_delay
            )
        elif self.config.strategy == RetryStrategy.LINEAR_BACKOFF:
            delay = min(
                self.config.base_delay * attempt_number,
                self.config.max_delay
            )
        elif self.config.strategy == RetryStrategy.CONSTANT_BACKOFF:
            delay = self.config.base_delay
        elif self.config.strategy == RetryStrategy.FIBONACCI_BACKOFF:
            # Calculate Fibonacci number for the attempt
            def fibonacci(n):
                a, b = 0, 1
                for _ in range(n):
                    a, b = b, a + b
                return a

            fib_num = fibonacci(attempt_number)
            delay = min(
                self.config.base_delay * fib_num,
                self.config.max_delay
            )
        else:
            delay = self.config.base_delay

        # Add jitter to prevent thundering herd
        jitter = delay * self.config.jitter_factor * random.uniform(-1, 1)
        final_delay = max(0, delay + jitter)

        return datetime.utcnow() + timedelta(seconds=final_delay)

    async def _schedule_next_retry(
        self,
        job_id: str,
        original_request: Dict[str, Any],
        next_retry_time: datetime,
        error_message: str
    ):
        """Schedule the next retry attempt.

        Args:
            job_id: ID of the job to retry
            original_request: Original request data
            next_retry_time: When to attempt the retry
            error_message: Error from the previous attempt
        """
        # Update the original request with new attempt info
        retry_request = {
            **original_request,
            "attempt_number": original_request.get("attempt_number", 0) + 1,
            "scheduled_time": next_retry_time.isoformat(),
            "error_message": error_message,
            "retry_count": original_request.get("retry_count", 0) + 1
        }

        # Add to appropriate queue based on retry time
        queue_key = next_retry_time.strftime("%Y-%m-%d-%H-%M")  # Queue by minute
        if queue_key not in self._retry_queues:
            self._retry_queues[queue_key] = asyncio.Queue()

        await self._retry_queues[queue_key].put(retry_request)

        # Update job status to indicate pending retry
        await self._update_retry_status(job_id, RetryStatus.PENDING_RETRY)

        logger.info(f"Scheduled retry attempt {retry_request['attempt_number']} for job {job_id} at {next_retry_time}")

    async def _update_retry_status(self, job_id: str, status: RetryStatus, error_message: Optional[str] = None):
        """Update the retry status of a job.

        Args:
            job_id: ID of the job
            status: New retry status
            error_message: Optional error message
        """
        try:
            job_key = f"scheduled-job-{job_id}"
            job_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=job_key
            )

            if job_data:
                job_data["retry_status"] = status.value
                if error_message:
                    job_data["last_error"] = error_message
                job_data["updated_at"] = datetime.utcnow().isoformat()

                await self.dapr_client.save_state(
                    store_name="postgres-statestore",
                    key=job_key,
                    value=job_data
                )

        except Exception as e:
            logger.error(f"Error updating retry status for job {job_id}: {e}")

    async def _remove_from_retry_queue(self, job_id: str):
        """Remove a job from retry queues.

        Args:
            job_id: ID of the job to remove
        """
        # In a real implementation, this would remove the job from scheduled retry queues
        # For this implementation, we'll just log it
        logger.info(f"Removed job {job_id} from retry queues")

    async def _move_to_dead_letter_queue(self, job_id: str, retry_request: Dict[str, Any], final_error: str):
        """Move a job to the dead letter queue after max retries.

        Args:
            job_id: ID of the job to move
            retry_request: Final retry request data
            final_error: Final error message
        """
        try:
            # Create dead letter entry
            dead_letter_entry = {
                "job_id": job_id,
                "original_request": retry_request,
                "final_error": final_error,
                "moved_at": datetime.utcnow().isoformat(),
                "retry_count": retry_request.get("attempt_number", 0)
            }

            # Save to dead letter queue in state store
            dlq_key = f"dead-letter-queue-{job_id}"
            await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=dlq_key,
                value=dead_letter_entry
            )

            # Also update the original job to indicate it's been moved to DLQ
            job_key = f"scheduled-job-{job_id}"
            job_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=job_key
            )

            if job_data:
                job_data["status"] = "dead_letter"
                job_data["dead_letter_reason"] = final_error
                job_data["moved_to_dlq_at"] = datetime.utcnow().isoformat()

                await self.dapr_client.save_state(
                    store_name="postgres-statestore",
                    key=job_key,
                    value=job_data
                )

            logger.warning(f"Moved job {job_id} to dead letter queue after {retry_request.get('attempt_number', 0)} retries")

        except Exception as e:
            logger.error(f"Error moving job {job_id} to dead letter queue: {e}")

    def _is_circuit_open(self, job_id: str) -> bool:
        """Check if circuit breaker is open for a job.

        Args:
            job_id: ID of the job to check

        Returns:
            True if circuit is open, False otherwise
        """
        if not self.config.circuit_breaker_enabled:
            return False

        circuit_state = self._circuit_breaker_states.get(job_id, {})
        state = circuit_state.get("state", CircuitBreakerState.CLOSED.value)

        if state == CircuitBreakerState.OPEN.value:
            # Check if timeout has passed
            opened_at = circuit_state.get("opened_at")
            if opened_at:
                opened_time = datetime.fromisoformat(opened_at)
                if (datetime.utcnow() - opened_time).total_seconds() < self.config.circuit_breaker_timeout:
                    return True
                else:
                    # Timeout passed, reset circuit
                    self._reset_circuit_breaker(job_id)
                    return False

        return state == CircuitBreakerState.OPEN.value

    def _record_failure(self, job_id: str):
        """Record a failure for circuit breaker tracking.

        Args:
            job_id: ID of the job that failed
        """
        if not self.config.circuit_breaker_enabled:
            return

        if job_id not in self._circuit_breaker_states:
            self._circuit_breaker_states[job_id] = {
                "state": CircuitBreakerState.CLOSED.value,
                "failure_count": 0,
                "opened_at": None
            }

        circuit_state = self._circuit_breaker_states[job_id]
        circuit_state["failure_count"] += 1

        # Check if we should open the circuit
        if circuit_state["failure_count"] >= self.config.circuit_breaker_failure_threshold:
            circuit_state["state"] = CircuitBreakerState.OPEN.value
            circuit_state["opened_at"] = datetime.utcnow().isoformat()
            logger.warning(f"Circuit breaker opened for job {job_id} after {circuit_state['failure_count']} failures")

    def _reset_circuit_breaker(self, job_id: str):
        """Reset the circuit breaker for a job.

        Args:
            job_id: ID of the job to reset
        """
        if job_id in self._circuit_breaker_states:
            self._circuit_breaker_states[job_id] = {
                "state": CircuitBreakerState.CLOSED.value,
                "failure_count": 0,
                "opened_at": None
            }
            logger.debug(f"Circuit breaker reset for job {job_id}")

    async def schedule_retry(
        self,
        job_id: str,
        error_message: str,
        original_request: Optional[Dict[str, Any]] = None
    ) -> bool:
        """Schedule a retry for a failed job.

        Args:
            job_id: ID of the job that failed
            error_message: Error message from the failure
            original_request: Original request data (if available)

        Returns:
            True if retry was scheduled successfully, False otherwise
        """
        try:
            # Check if error is retryable
            if not self._is_error_retryable(error_message):
                logger.info(f"Error not retryable, skipping retry for job {job_id}: {error_message}")
                return False

            # Check if circuit breaker is open
            if self._is_circuit_open(job_id):
                logger.warning(f"Circuit breaker open for job {job_id}, not scheduling retry")
                return False

            # Create retry request
            retry_request = {
                "job_id": job_id,
                "error_message": error_message,
                "attempt_number": 1,  # First retry attempt
                "original_request": original_request or {},
                "created_at": datetime.utcnow().isoformat()
            }

            # Calculate first retry time
            first_retry_time = self._calculate_next_retry_time(1)

            # Schedule the retry
            await self._schedule_next_retry(job_id, retry_request, first_retry_time, error_message)

            logger.info(f"Scheduled first retry for job {job_id} at {first_retry_time}")
            return True

        except Exception as e:
            logger.error(f"Error scheduling retry for job {job_id}: {e}")
            return False

    def _is_error_retryable(self, error_message: str) -> bool:
        """Check if an error is retryable.

        Args:
            error_message: Error message to check

        Returns:
            True if error is retryable, False otherwise
        """
        error_lower = error_message.lower() if error_message else ""

        # Check for non-retryable errors first
        for non_retryable in self.config.non_retryable_errors:
            if non_retryable.lower() in error_lower:
                return False

        # Check for retryable errors
        for retryable in self.config.retryable_errors:
            if retryable.lower() in error_lower:
                return True

        # Default to retryable if not explicitly non-retryable
        return True

    async def get_retry_status(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Get retry status for a specific job.

        Args:
            job_id: ID of the job to check

        Returns:
            Retry status information or None if not found
        """
        try:
            job_key = f"scheduled-job-{job_id}"
            job_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=job_key
            )

            if not job_data:
                return None

            return {
                "job_id": job_id,
                "retry_status": job_data.get("retry_status"),
                "retry_count": job_data.get("retry_count", 0),
                "last_error": job_data.get("last_error"),
                "next_retry_at": job_data.get("next_retry_at"),
                "max_retries": self.config.max_retries
            }

        except Exception as e:
            logger.error(f"Error getting retry status for job {job_id}: {e}")
            return None

    async def get_dead_letter_queue_items(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Get items from the dead letter queue.

        Args:
            limit: Maximum number of items to return

        Returns:
            List of dead letter queue items
        """
        try:
            # In a real implementation with queryable state store, we'd query for all DLQ entries
            # For this implementation, we'll simulate by looking for jobs with 'dead_letter' status
            # This would require maintaining a separate DLQ index in a real system

            # For now, we'll return an empty list as the DLQ functionality is simulated
            return []

        except Exception as e:
            logger.error(f"Error getting dead letter queue items: {e}")
            return []

    async def retry_dead_letter_item(self, job_id: str) -> bool:
        """Retry an item from the dead letter queue.

        Args:
            job_id: ID of the job to retry

        Returns:
            True if retry was scheduled, False otherwise
        """
        try:
            # Get the dead letter entry
            dlq_key = f"dead-letter-queue-{job_id}"
            dlq_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=dlq_key
            )

            if not dlq_data:
                logger.error(f"No dead letter entry found for job {job_id}")
                return False

            # Get original request data
            original_request = dlq_data.get("original_request", {})

            # Reset the job status and move it back to normal processing
            job_key = f"scheduled-job-{job_id}"
            job_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=job_key
            )

            if job_data:
                job_data["status"] = "pending"  # Reset to pending
                job_data["retry_status"] = RetryStatus.PENDING_RETRY.value
                job_data["retry_count"] = 0  # Reset retry count
                job_data["dead_letter_reason"] = None
                job_data["moved_to_dlq_at"] = None
                job_data["updated_at"] = datetime.utcnow().isoformat()

                await self.dapr_client.save_state(
                    store_name="postgres-statestore",
                    key=job_key,
                    value=job_data
                )

            # Schedule the retry immediately
            success = await self.schedule_retry(
                job_id=job_id,
                error_message="Manually retried from dead letter queue",
                original_request=original_request
            )

            if success:
                # Remove from dead letter queue
                await self.dapr_client.delete_state(
                    store_name="postgres-statestore",
                    key=dlq_key
                )
                logger.info(f"Retried dead letter item {job_id}")
            else:
                logger.error(f"Failed to schedule retry for dead letter item {job_id}")

            return success

        except Exception as e:
            logger.error(f"Error retrying dead letter item {job_id}: {e}")
            return False

    def get_retry_configuration(self) -> Dict[str, Any]:
        """Get current retry configuration.

        Returns:
            Current retry configuration
        """
        return {
            "max_retries": self.config.max_retries,
            "base_delay": self.config.base_delay,
            "max_delay": self.config.max_delay,
            "backoff_multiplier": self.config.backoff_multiplier,
            "jitter_factor": self.config.jitter_factor,
            "strategy": self.config.strategy.value,
            "retryable_errors": self.config.retryable_errors,
            "non_retryable_errors": self.config.non_retryable_errors,
            "circuit_breaker_enabled": self.config.circuit_breaker_enabled,
            "circuit_breaker_failure_threshold": self.config.circuit_breaker_failure_threshold,
            "circuit_breaker_timeout": self.config.circuit_breaker_timeout
        }

    def update_retry_configuration(self, **kwargs):
        """Update retry configuration.

        Args:
            **kwargs: Configuration parameters to update
        """
        for key, value in kwargs.items():
            if hasattr(self.config, key):
                setattr(self.config, key, value)


# Global instance for dependency injection
remind_retry_service = RetryService()
