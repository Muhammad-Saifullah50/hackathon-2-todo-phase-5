"""Dapr-based scheduler service for managing task reminders.

This module provides scheduling capabilities for task reminders using Dapr
building blocks, with support for recurring tasks, time zones, and reliable execution.
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional, Callable
from datetime import datetime, timedelta
from enum import Enum
from dataclasses import dataclass
import pytz
from uuid import uuid4

from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client
from src.services.task_event_publisher import task_event_publisher_service

logger = logging.getLogger(__name__)


class ScheduleType(Enum):
    """Types of scheduling patterns."""

    ONCE = "once"
    RECURRING = "recurring"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"


class ScheduleStatus(Enum):
    """Status of scheduled jobs."""

    PENDING = "pending"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    MISSED = "missed"


@dataclass
class ScheduleJob:
    """Representation of a scheduled job."""

    id: str
    name: str
    schedule_type: ScheduleType
    scheduled_time: datetime
    task_id: str
    user_id: str
    payload: Dict[str, Any]
    status: ScheduleStatus
    created_at: datetime
    updated_at: datetime
    next_run_time: Optional[datetime] = None
    recurrence_pattern: Optional[str] = None  # For recurring jobs
    timezone: str = "UTC"
    retry_count: int = 0
    max_retries: int = 3
    error_message: Optional[str] = None


class SchedulerConfig:
    """Configuration for the scheduler service."""

    def __init__(
        self,
        poll_interval: float = 1.0,  # seconds
        max_concurrent_jobs: int = 10,
        cleanup_interval: float = 3600,  # seconds
        retention_days: int = 30  # days to keep completed jobs
    ):
        self.poll_interval = poll_interval
        self.max_concurrent_jobs = max_concurrent_jobs
        self.cleanup_interval = cleanup_interval
        self.retention_days = retention_days


class SchedulerService:
    """Service for managing scheduled task reminders."""

    def __init__(self, config: Optional[SchedulerConfig] = None, dapr_client=None):
        self.config = config or SchedulerConfig()
        self.dapr_client = dapr_client or dapr_service_client
        self._running = False
        self._scheduler_task: Optional[asyncio.Task] = None
        self._job_queue: asyncio.Queue = asyncio.Queue()
        self._active_jobs: Dict[str, asyncio.Task] = {}
        self._timezone = pytz.UTC

    async def start_scheduler(self):
        """Start the scheduler service."""
        if self._running:
            logger.warning("Scheduler is already running")
            return

        self._running = True
        self._scheduler_task = asyncio.create_task(self._scheduler_loop())
        logger.info("Scheduler started")

    async def stop_scheduler(self):
        """Stop the scheduler service."""
        if not self._running:
            logger.warning("Scheduler is not running")
            return

        self._running = False

        # Cancel the scheduler loop
        if self._scheduler_task:
            self._scheduler_task.cancel()
            try:
                await self._scheduler_task
            except asyncio.CancelledError:
                pass

        # Cancel all active jobs
        for job_id, task in self._active_jobs.items():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        self._active_jobs.clear()
        logger.info("Scheduler stopped")

    async def _scheduler_loop(self):
        """Main scheduler loop that checks for due jobs."""
        while self._running:
            try:
                # Find and execute due jobs
                await self._execute_due_jobs()

                # Sleep for poll interval
                await asyncio.sleep(self.config.poll_interval)

            except Exception as e:
                logger.error(f"Error in scheduler loop: {e}")
                await asyncio.sleep(self.config.poll_interval)  # Continue despite error

    async def _execute_due_jobs(self):
        """Find and execute jobs that are due."""
        now = datetime.utcnow()

        # Get all pending jobs from state store
        pending_jobs = await self._get_pending_jobs()

        for job in pending_jobs:
            if job.scheduled_time <= now and job.status == ScheduleStatus.PENDING:
                # Check if job is already executing
                if job.id in self._active_jobs:
                    continue

                # Check max concurrent jobs limit
                if len(self._active_jobs) >= self.config.max_concurrent_jobs:
                    continue

                # Execute the job asynchronously
                job_task = asyncio.create_task(self._execute_job(job))
                self._active_jobs[job.id] = job_task

                # Add callback to remove from active jobs when done
                def remove_completed_job(job_id):
                    if job_id in self._active_jobs:
                        del self._active_jobs[job_id]

                job_task.add_done_callback(lambda f, jid=job.id: remove_completed_job(jid))

    async def _get_pending_jobs(self) -> List[ScheduleJob]:
        """Get all pending jobs from the state store."""
        try:
            # In a real implementation, we would query the state store for pending jobs
            # For now, we'll simulate by checking a specific key pattern
            # This would be implemented with a queryable state store in production

            # For this implementation, we'll maintain an in-memory list
            # In a production system, this would use Dapr's query capability
            # or maintain an index of scheduled jobs

            # Since we can't query the state store directly with this SDK,
            # we'll use a different approach: maintain an index
            index_key = "scheduled-jobs-index"
            try:
                index_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=index_key
                )

                if not index_data:
                    return []

                job_ids = index_data.get("job_ids", [])
                jobs = []

                for job_id in job_ids:
                    job_data = await self.dapr_client.get_state(
                        store_name="postgres-statestore",
                        key=f"scheduled-job-{job_id}"
                    )
                    if job_data and job_data.get("status") == ScheduleStatus.PENDING.value:
                        job = self._dict_to_schedule_job(job_data)
                        jobs.append(job)

                return jobs

            except Exception as e:
                logger.error(f"Error getting pending jobs: {e}")
                return []

        except Exception as e:
            logger.error(f"Error retrieving pending jobs: {e}")
            return []

    async def _execute_job(self, job: ScheduleJob):
        """Execute a scheduled job."""
        try:
            # Update job status to executing
            job.status = ScheduleStatus.EXECUTING
            job.updated_at = datetime.utcnow()
            await self._save_job(job)

            # Execute the job based on its type
            success = await self._perform_job_action(job)

            if success:
                # Handle recurrence or mark as completed
                if job.schedule_type != ScheduleType.ONCE:
                    next_run = await self._calculate_next_run(job)
                    if next_run:
                        # Reschedule the job
                        job.scheduled_time = next_run
                        job.next_run_time = next_run
                        job.status = ScheduleStatus.PENDING
                    else:
                        job.status = ScheduleStatus.COMPLETED
                else:
                    job.status = ScheduleStatus.COMPLETED
            else:
                # Handle failure
                job.retry_count += 1
                if job.retry_count >= job.max_retries:
                    job.status = ScheduleStatus.FAILED
                    job.error_message = "Max retries exceeded"
                else:
                    # Retry with exponential backoff
                    backoff = 2 ** job.retry_count  # seconds
                    job.scheduled_time = datetime.utcnow() + timedelta(seconds=backoff)
                    job.status = ScheduleStatus.PENDING
                    job.error_message = f"Retry {job.retry_count}/{job.max_retries}"

            job.updated_at = datetime.utcnow()
            await self._save_job(job)

        except Exception as e:
            logger.error(f"Error executing job {job.id}: {e}")

            job.status = ScheduleStatus.FAILED
            job.error_message = str(e)
            job.updated_at = datetime.utcnow()
            await self._save_job(job)

    async def _perform_job_action(self, job: ScheduleJob) -> bool:
        """Perform the action associated with the job."""
        try:
            if job.payload.get("action") == "send_reminder":
                # Send reminder notification
                await self._send_reminder(job)
                return True
            elif job.payload.get("action") == "create_task":
                # Create a new task
                await self._create_task(job)
                return True
            elif job.payload.get("action") == "update_task":
                # Update an existing task
                await self._update_task(job)
                return True
            else:
                # Custom action - this would typically be a service invocation
                await self._invoke_custom_action(job)
                return True

        except Exception as e:
            logger.error(f"Error performing job action for {job.id}: {e}")
            return False

    async def _send_reminder(self, job: ScheduleJob):
        """Send a reminder notification."""
        # Publish a reminder event via Dapr pub/sub
        reminder_data = {
            "job_id": job.id,
            "task_id": job.task_id,
            "user_id": job.user_id,
            "message": job.payload.get("message", f"Reminder for task {job.task_id}"),
            "timestamp": datetime.utcnow().isoformat(),
            "priority": job.payload.get("priority", "normal")
        }

        await task_event_publisher_service.publish_task_event(
            event_type="task_reminder",
            task_id=job.task_id,
            user_id=job.user_id,
            payload=reminder_data
        )

        logger.info(f"Reminder sent for job {job.id}, task {job.task_id}")

    async def _create_task(self, job: ScheduleJob):
        """Create a new task based on job payload."""
        # This would typically involve calling the tasks API
        # For now, we'll simulate by publishing an event
        task_data = {
            "job_id": job.id,
            "original_task_id": job.task_id,
            "user_id": job.user_id,
            "title": job.payload.get("title", f"Recurring task from {job.task_id}"),
            "description": job.payload.get("description", ""),
            "due_date": job.payload.get("due_date"),
            "timestamp": datetime.utcnow().isoformat()
        }

        await task_event_publisher_service.publish_task_event(
            event_type="task_created",
            task_id=job.task_id,
            user_id=job.user_id,
            payload=task_data
        )

        logger.info(f"Task created for job {job.id}")

    async def _update_task(self, job: ScheduleJob):
        """Update an existing task based on job payload."""
        # This would typically involve calling the tasks API
        task_data = {
            "job_id": job.id,
            "task_id": job.task_id,
            "user_id": job.user_id,
            "updates": job.payload.get("updates", {}),
            "timestamp": datetime.utcnow().isoformat()
        }

        await task_event_publisher_service.publish_task_event(
            event_type="task_updated",
            task_id=job.task_id,
            user_id=job.user_id,
            payload=task_data
        )

        logger.info(f"Task updated for job {job.id}")

    async def _invoke_custom_action(self, job: ScheduleJob):
        """Invoke a custom action defined in the job payload."""
        action_config = job.payload.get("custom_action", {})
        app_id = action_config.get("app_id")
        method = action_config.get("method")
        data = action_config.get("data", {})

        if app_id and method:
            try:
                result = await self.dapr_client.invoke_service(
                    app_id=app_id,
                    method=method,
                    data=data
                )
                logger.info(f"Custom action completed for job {job.id}: {result}")
            except Exception as e:
                logger.error(f"Custom action failed for job {job.id}: {e}")
                raise
        else:
            logger.warning(f"No custom action defined for job {job.id}")

    async def _calculate_next_run(self, job: ScheduleJob) -> Optional[datetime]:
        """Calculate the next run time for a recurring job."""
        if job.schedule_type == ScheduleType.RECURRING and job.recurrence_pattern:
            # Parse recurrence pattern (simple implementation)
            pattern = job.recurrence_pattern.lower()

            if pattern.startswith("every_"):
                # Format: every_X_units (e.g., every_1_day, every_3_hours)
                try:
                    parts = pattern.split("_")
                    if len(parts) >= 3:
                        quantity = int(parts[1])
                        unit = parts[2]

                        if unit.startswith("hour"):
                            return job.scheduled_time + timedelta(hours=quantity)
                        elif unit.startswith("day"):
                            return job.scheduled_time + timedelta(days=quantity)
                        elif unit.startswith("week"):
                            return job.scheduled_time + timedelta(weeks=quantity)
                        elif unit.startswith("month"):
                            # Approximate month (30 days)
                            return job.scheduled_time + timedelta(days=quantity * 30)
                        elif unit.startswith("year"):
                            # Approximate year (365 days)
                            return job.scheduled_time + timedelta(days=quantity * 365)
                except (ValueError, IndexError):
                    pass
        elif job.schedule_type == ScheduleType.DAILY:
            return job.scheduled_time + timedelta(days=1)
        elif job.schedule_type == ScheduleType.WEEKLY:
            return job.scheduled_time + timedelta(weeks=1)
        elif job.schedule_type == ScheduleType.MONTHLY:
            # Add approximately one month
            return job.scheduled_time + timedelta(days=30)
        elif job.schedule_type == ScheduleType.YEARLY:
            # Add approximately one year
            return job.scheduled_time + timedelta(days=365)

        return None

    async def create_schedule_job(
        self,
        name: str,
        schedule_type: ScheduleType,
        scheduled_time: datetime,
        task_id: str,
        user_id: str,
        payload: Dict[str, Any],
        recurrence_pattern: Optional[str] = None,
        timezone: str = "UTC",
        max_retries: int = 3
    ) -> str:
        """Create a new scheduled job.

        Args:
            name: Name of the job
            schedule_type: Type of schedule
            scheduled_time: When the job should run
            task_id: Associated task ID
            user_id: User ID
            payload: Job-specific data
            recurrence_pattern: Pattern for recurring jobs
            timezone: Timezone for the job
            max_retries: Maximum number of retries

        Returns:
            Job ID
        """
        job_id = f"job-{uuid4()}"

        job = ScheduleJob(
            id=job_id,
            name=name,
            schedule_type=schedule_type,
            scheduled_time=scheduled_time,
            task_id=task_id,
            user_id=user_id,
            payload=payload,
            status=ScheduleStatus.PENDING,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
            recurrence_pattern=recurrence_pattern,
            timezone=timezone,
            max_retries=max_retries
        )

        await self._save_job(job)

        # Add to index
        await self._add_job_to_index(job_id)

        logger.info(f"Created scheduled job {job_id} for {scheduled_time}")
        return job_id

    async def _save_job(self, job: ScheduleJob):
        """Save a job to the state store."""
        job_data = {
            "id": job.id,
            "name": job.name,
            "schedule_type": job.schedule_type.value,
            "scheduled_time": job.scheduled_time.isoformat(),
            "task_id": job.task_id,
            "user_id": job.user_id,
            "payload": job.payload,
            "status": job.status.value,
            "created_at": job.created_at.isoformat(),
            "updated_at": job.updated_at.isoformat(),
            "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
            "recurrence_pattern": job.recurrence_pattern,
            "timezone": job.timezone,
            "retry_count": job.retry_count,
            "max_retries": job.max_retries,
            "error_message": job.error_message
        }

        await self.dapr_client.save_state(
            store_name="postgres-statestore",
            key=f"scheduled-job-{job.id}",
            value=job_data
        )

    async def _add_job_to_index(self, job_id: str):
        """Add a job ID to the index."""
        index_key = "scheduled-jobs-index"

        index_data = await self.dapr_client.get_state(
            store_name="postgres-statestore",
            key=index_key
        )

        if not index_data:
            index_data = {"job_ids": []}

        if job_id not in index_data["job_ids"]:
            index_data["job_ids"].append(job_id)

        await self.dapr_client.save_state(
            store_name="postgres-statestore",
            key=index_key,
            value=index_data
        )

    async def get_job(self, job_id: str) -> Optional[ScheduleJob]:
        """Get a specific job by ID."""
        try:
            job_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=f"scheduled-job-{job_id}"
            )

            if not job_data:
                return None

            return self._dict_to_schedule_job(job_data)

        except Exception as e:
            logger.error(f"Error retrieving job {job_id}: {e}")
            return None

    async def cancel_job(self, job_id: str) -> bool:
        """Cancel a scheduled job."""
        job = await self.get_job(job_id)
        if not job:
            return False

        if job.status in [ScheduleStatus.COMPLETED, ScheduleStatus.FAILED, ScheduleStatus.CANCELLED]:
            return False  # Already completed/cancelled

        job.status = ScheduleStatus.CANCELLED
        job.updated_at = datetime.utcnow()
        await self._save_job(job)

        # Remove from active jobs if currently executing
        if job_id in self._active_jobs:
            task = self._active_jobs[job_id]
            task.cancel()
            del self._active_jobs[job_id]

        logger.info(f"Cancelled job {job_id}")
        return True

    async def get_jobs_by_user(self, user_id: str) -> List[ScheduleJob]:
        """Get all jobs for a specific user."""
        try:
            index_key = "scheduled-jobs-index"
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            if not index_data:
                return []

            all_job_ids = index_data.get("job_ids", [])
            user_jobs = []

            for job_id in all_job_ids:
                job_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=f"scheduled-job-{job_id}"
                )

                if job_data and job_data.get("user_id") == user_id:
                    job = self._dict_to_schedule_job(job_data)
                    user_jobs.append(job)

            return user_jobs

        except Exception as e:
            logger.error(f"Error retrieving jobs for user {user_id}: {e}")
            return []

    async def get_jobs_by_status(self, status: ScheduleStatus) -> List[ScheduleJob]:
        """Get all jobs with a specific status."""
        try:
            index_key = "scheduled-jobs-index"
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            if not index_data:
                return []

            all_job_ids = index_data.get("job_ids", [])
            status_jobs = []

            for job_id in all_job_ids:
                job_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=f"scheduled-job-{job_id}"
                )

                if job_data and job_data.get("status") == status.value:
                    job = self._dict_to_schedule_job(job_data)
                    status_jobs.append(job)

            return status_jobs

        except Exception as e:
            logger.error(f"Error retrieving jobs with status {status.value}: {e}")
            return []

    def _dict_to_schedule_job(self, data: Dict[str, Any]) -> ScheduleJob:
        """Convert dictionary data to ScheduleJob object."""
        return ScheduleJob(
            id=data["id"],
            name=data["name"],
            schedule_type=ScheduleType(data["schedule_type"]),
            scheduled_time=datetime.fromisoformat(data["scheduled_time"]),
            task_id=data["task_id"],
            user_id=data["user_id"],
            payload=data["payload"],
            status=ScheduleStatus(data["status"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
            next_run_time=datetime.fromisoformat(data["next_run_time"]) if data["next_run_time"] else None,
            recurrence_pattern=data.get("recurrence_pattern"),
            timezone=data.get("timezone", "UTC"),
            retry_count=data.get("retry_count", 0),
            max_retries=data.get("max_retries", 3),
            error_message=data.get("error_message")
        )

    async def cleanup_completed_jobs(self):
        """Clean up old completed jobs to free up storage."""
        try:
            cutoff_date = datetime.utcnow() - timedelta(days=self.config.retention_days)

            completed_jobs = await self.get_jobs_by_status(ScheduleStatus.COMPLETED)

            cleaned_count = 0
            for job in completed_jobs:
                if job.updated_at < cutoff_date:
                    # Remove job from state store
                    await self.dapr_client.delete_state(
                        store_name="postgres-statestore",
                        key=f"scheduled-job-{job.id}"
                    )

                    # Remove from index
                    await self._remove_job_from_index(job.id)
                    cleaned_count += 1

            logger.info(f"Cleaned up {cleaned_count} completed jobs")

        except Exception as e:
            logger.error(f"Error during job cleanup: {e}")

    async def _remove_job_from_index(self, job_id: str):
        """Remove a job ID from the index."""
        index_key = "scheduled-jobs-index"

        index_data = await self.dapr_client.get_state(
            store_name="postgres-statestore",
            key=index_key
        )

        if index_data and job_id in index_data.get("job_ids", []):
            index_data["job_ids"].remove(job_id)

            await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=index_key,
                value=index_data
            )


# Global instance for dependency injection
scheduler_service = SchedulerService()
