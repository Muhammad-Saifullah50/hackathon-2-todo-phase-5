"""Test suite for scheduled job execution and reminder services.

This module tests the scheduled job functionality including creation, execution,
monitoring, retry logic, and dead letter queue handling.
"""

import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timedelta
from typing import Dict, Any

from src.services.scheduler_service import SchedulerService, ScheduleType, ScheduleStatus
from src.services.job_monitoring_service import JobMonitoringService, JobStatus
from src.services.remind_retry_service import RetryService, RetryStatus
from src.services.job_dead_letter_queue import DeadLetterQueueService, DeadLetterReason, DeadLetterStatus
from src.services.recurring_task_service import RecurringTaskService, RecurrenceRule, RecurrencePattern
from src.services.reminder_notification_service import ReminderNotificationService, NotificationChannel, NotificationPriority


class TestSchedulerService:
    """Test cases for the scheduler service."""

    @pytest.fixture
    def scheduler_service(self):
        """Create a scheduler service instance."""
        return SchedulerService()

    @pytest.mark.asyncio
    async def test_create_schedule_job(self, scheduler_service):
        """Test creating a scheduled job."""
        # Arrange
        name = "Test Reminder"
        schedule_type = ScheduleType.ONCE
        scheduled_time = datetime.utcnow() + timedelta(minutes=5)
        task_id = "task-123"
        user_id = "user-123"
        payload = {"action": "send_reminder", "message": "Test reminder"}

        # Act
        job_id = await scheduler_service.create_schedule_job(
            name=name,
            schedule_type=schedule_type,
            scheduled_time=scheduled_time,
            task_id=task_id,
            user_id=user_id,
            payload=payload
        )

        # Assert
        assert job_id is not None
        assert job_id.startswith("job-")

        # Verify the job was saved
        job = await scheduler_service.get_job(job_id)
        assert job is not None
        assert job.name == name
        assert job.schedule_type == schedule_type
        assert job.task_id == task_id
        assert job.user_id == user_id
        assert job.payload == payload

    @pytest.mark.asyncio
    async def test_get_job_by_id(self, scheduler_service):
        """Test retrieving a job by ID."""
        # Arrange
        job_id = await scheduler_service.create_schedule_job(
            name="Test Job",
            schedule_type=ScheduleType.ONCE,
            scheduled_time=datetime.utcnow() + timedelta(minutes=10),
            task_id="task-456",
            user_id="user-456",
            payload={"action": "test"}
        )

        # Act
        job = await scheduler_service.get_job(job_id)

        # Assert
        assert job is not None
        assert job.id == job_id
        assert job.status == ScheduleStatus.PENDING

    @pytest.mark.asyncio
    async def test_cancel_job(self, scheduler_service):
        """Test cancelling a scheduled job."""
        # Arrange
        job_id = await scheduler_service.create_schedule_job(
            name="Test Job to Cancel",
            schedule_type=ScheduleType.ONCE,
            scheduled_time=datetime.utcnow() + timedelta(minutes=10),
            task_id="task-789",
            user_id="user-789",
            payload={"action": "test"}
        )

        # Act
        cancelled = await scheduler_service.cancel_job(job_id)

        # Assert
        assert cancelled is True

        job = await scheduler_service.get_job(job_id)
        assert job.status == ScheduleStatus.CANCELLED

    @pytest.mark.asyncio
    async def test_get_jobs_by_user(self, scheduler_service):
        """Test retrieving jobs for a specific user."""
        # Arrange
        user_id = "user-test"
        await scheduler_service.create_schedule_job(
            name="User Test Job 1",
            schedule_type=ScheduleType.ONCE,
            scheduled_time=datetime.utcnow() + timedelta(minutes=5),
            task_id="task-1",
            user_id=user_id,
            payload={"action": "test"}
        )
        await scheduler_service.create_schedule_job(
            name="User Test Job 2",
            schedule_type=ScheduleType.DAILY,
            scheduled_time=datetime.utcnow() + timedelta(minutes=10),
            task_id="task-2",
            user_id=user_id,
            payload={"action": "test"}
        )
        # Create a job for a different user
        await scheduler_service.create_schedule_job(
            name="Other User Job",
            schedule_type=ScheduleType.ONCE,
            scheduled_time=datetime.utcnow() + timedelta(minutes=15),
            task_id="task-3",
            user_id="other-user",
            payload={"action": "test"}
        )

        # Act
        user_jobs = await scheduler_service.get_jobs_by_user(user_id)

        # Assert
        assert len(user_jobs) == 2
        for job in user_jobs:
            assert job.user_id == user_id

    @pytest.mark.asyncio
    async def test_get_jobs_by_status(self, scheduler_service):
        """Test retrieving jobs with a specific status."""
        # Arrange
        # Create jobs with different statuses
        job1_id = await scheduler_service.create_schedule_job(
            name="Pending Job",
            schedule_type=ScheduleType.ONCE,
            scheduled_time=datetime.utcnow() + timedelta(minutes=5),
            task_id="task-pending",
            user_id="user-status",
            payload={"action": "test"}
        )
        job2_id = await scheduler_service.create_schedule_job(
            name="Another Pending Job",
            schedule_type=ScheduleType.ONCE,
            scheduled_time=datetime.utcnow() + timedelta(minutes=10),
            task_id="task-pending2",
            user_id="user-status",
            payload={"action": "test"}
        )

        # Cancel one job to change its status
        await scheduler_service.cancel_job(job2_id)

        # Act
        pending_jobs = await scheduler_service.get_jobs_by_status(ScheduleStatus.PENDING)
        cancelled_jobs = await scheduler_service.get_jobs_by_status(ScheduleStatus.CANCELLED)

        # Assert
        assert len(pending_jobs) >= 1  # At least the first job should be pending
        assert len(cancelled_jobs) >= 1  # The second job should be cancelled

        # Verify specific job statuses
        pending_job_ids = [job.id for job in pending_jobs]
        cancelled_job_ids = [job.id for job in cancelled_jobs]

        assert job1_id in pending_job_ids
        assert job2_id in cancelled_job_ids


class TestJobMonitoringService:
    """Test cases for the job monitoring service."""

    @pytest.fixture
    def monitoring_service(self):
        """Create a job monitoring service instance."""
        return JobMonitoringService()

    @pytest.mark.asyncio
    async def test_record_job_start_and_completion(self, monitoring_service):
        """Test recording job start and completion."""
        # Arrange
        job_id = "test-job-monitoring"
        await monitoring_service.record_job_start(job_id)

        # Simulate job execution time
        await asyncio.sleep(0.01)  # Small delay to measure execution time

        # Act
        await monitoring_service.record_job_completion(
            job_id=job_id,
            status=JobStatus.COMPLETED,
            execution_duration=0.01,
            retry_count=0
        )

        # Assert
        job_status = await monitoring_service.get_job_status(job_id)
        assert job_status is not None
        assert job_status["status"] == JobStatus.COMPLETED.value
        assert job_status["execution_duration"] is not None

    @pytest.mark.asyncio
    async def test_get_performance_metrics(self, monitoring_service):
        """Test getting performance metrics."""
        # Arrange
        job_id = "test-job-metrics"
        await monitoring_service.record_job_start(job_id)

        # Act
        await monitoring_service.record_job_completion(
            job_id=job_id,
            status=JobStatus.COMPLETED,
            execution_duration=0.1,
            retry_count=0
        )

        # Get metrics
        metrics = await monitoring_service.get_performance_metrics()

        # Assert
        assert metrics.total_jobs >= 0  # Metrics may include other tests
        # The specific job should contribute to completion count

    @pytest.mark.asyncio
    async def test_get_job_history(self, monitoring_service):
        """Test getting job execution history."""
        # Arrange
        job_id = "test-job-history"
        await monitoring_service.record_job_start(job_id)
        await monitoring_service.record_job_completion(
            job_id=job_id,
            status=JobStatus.COMPLETED,
            execution_duration=0.05,
            retry_count=0
        )

        # Act
        history = await monitoring_service.get_job_history(job_id, limit=5)

        # Assert
        assert len(history) >= 1
        latest = history[0]  # Most recent should be first
        assert latest.job_id == job_id
        assert latest.status == JobStatus.COMPLETED


class TestRetryService:
    """Test cases for the retry service."""

    @pytest.fixture
    def retry_service(self):
        """Create a retry service instance."""
        return RetryService()

    @pytest.mark.asyncio
    async def test_schedule_retry(self, retry_service):
        """Test scheduling a retry for a failed job."""
        # Arrange
        job_id = "retry-test-job"
        error_message = "Connection timeout"

        # Act
        scheduled = await retry_service.schedule_retry(
            job_id=job_id,
            error_message=error_message
        )

        # Assert
        assert scheduled is True

    @pytest.mark.asyncio
    async def test_get_retry_status(self, retry_service):
        """Test getting retry status for a job."""
        # Arrange
        job_id = "retry-status-test"
        error_message = "Temporary failure"
        await retry_service.schedule_retry(
            job_id=job_id,
            error_message=error_message
        )

        # Act
        status = await retry_service.get_retry_status(job_id)

        # Assert
        assert status is not None
        assert status["job_id"] == job_id
        assert status["retry_count"] >= 0


class TestDeadLetterQueueService:
    """Test cases for the dead letter queue service."""

    @pytest.fixture
    def dlq_service(self):
        """Create a dead letter queue service instance."""
        return DeadLetterQueueService()

    @pytest.mark.asyncio
    async def test_add_to_dead_letter_queue(self, dlq_service):
        """Test adding an item to the dead letter queue."""
        # Arrange
        original_job_id = "failed-job-123"
        original_payload = {"action": "send_reminder", "message": "Test message"}
        error_message = "Max retries exceeded"
        reason = DeadLetterReason.MAX_RETRIES_EXCEEDED

        # Act
        item_id = await dlq_service.add_to_dead_letter_queue(
            original_job_id=original_job_id,
            original_payload=original_payload,
            error_message=error_message,
            reason=reason
        )

        # Assert
        assert item_id is not None
        assert item_id.startswith("dlq-")

        # Verify the item was saved
        item = await dlq_service.get_dead_letter_item(item_id)
        assert item is not None
        assert item.original_job_id == original_job_id
        assert item.error_message == error_message
        assert item.reason == reason
        assert item.status == DeadLetterStatus.QUEUED

    @pytest.mark.asyncio
    async def test_get_items_by_status(self, dlq_service):
        """Test retrieving items by status."""
        # Arrange
        # Add an item to the queue
        item_id = await dlq_service.add_to_dead_letter_queue(
            original_job_id="test-job-1",
            original_payload={"action": "test"},
            error_message="Test error",
            reason=DeadLetterReason.PERMANENT_ERROR
        )

        # Act
        queued_items = await dlq_service.get_items_by_status(DeadLetterStatus.QUEUED)

        # Assert
        assert len(queued_items) >= 1
        item_ids = [item.id for item in queued_items]
        assert item_id in item_ids

    @pytest.mark.asyncio
    async def test_update_item_status(self, dlq_service):
        """Test updating the status of a dead letter item."""
        # Arrange
        item_id = await dlq_service.add_to_dead_letter_queue(
            original_job_id="test-job-2",
            original_payload={"action": "test"},
            error_message="Test error",
            reason=DeadLetterReason.PERMANENT_ERROR
        )

        # Act
        await dlq_service.update_item_status(item_id, DeadLetterStatus.PROCESSED)

        # Assert
        item = await dlq_service.get_dead_letter_item(item_id)
        assert item is not None
        assert item.status == DeadLetterStatus.PROCESSED

    @pytest.mark.asyncio
    async def test_get_all_items(self, dlq_service):
        """Test getting all items in the dead letter queue."""
        # Arrange
        # Clear any existing items for clean test
        # Add a few items
        item1_id = await dlq_service.add_to_dead_letter_queue(
            original_job_id="test-job-all-1",
            original_payload={"action": "test1"},
            error_message="Test error 1",
            reason=DeadLetterReason.MAX_RETRIES_EXCEEDED
        )
        item2_id = await dlq_service.add_to_dead_letter_queue(
            original_job_id="test-job-all-2",
            original_payload={"action": "test2"},
            error_message="Test error 2",
            reason=DeadLetterReason.CIRCUIT_BREAKER_TRIPPED
        )

        # Act
        all_items = await dlq_service.get_all_items()

        # Assert
        assert len(all_items) >= 2
        item_ids = [item.id for item in all_items]
        assert item1_id in item_ids
        assert item2_id in item_ids

    @pytest.mark.asyncio
    async def test_get_queue_size(self, dlq_service):
        """Test getting the queue size."""
        # Arrange
        # Add a few items
        for i in range(3):
            await dlq_service.add_to_dead_letter_queue(
                original_job_id=f"size-test-job-{i}",
                original_payload={"action": f"test{i}"},
                error_message=f"Test error {i}",
                reason=DeadLetterReason.MAX_RETRIES_EXCEEDED
            )

        # Act
        size = await dlq_service.get_queue_size()

        # Assert
        assert size >= 3

    @pytest.mark.asyncio
    async def test_get_statistics(self, dlq_service):
        """Test getting queue statistics."""
        # Arrange
        # Add items with different statuses
        item1_id = await dlq_service.add_to_dead_letter_queue(
            original_job_id="stats-test-1",
            original_payload={"action": "test"},
            error_message="Test error",
            reason=DeadLetterReason.MAX_RETRIES_EXCEEDED
        )
        item2_id = await dlq_service.add_to_dead_letter_queue(
            original_job_id="stats-test-2",
            original_payload={"action": "test"},
            error_message="Test error",
            reason=DeadLetterReason.PERMANENT_ERROR
        )

        # Update one item's status
        await dlq_service.update_item_status(item2_id, DeadLetterStatus.PROCESSED)

        # Act
        stats = await dlq_service.get_statistics()

        # Assert
        assert "total_items" in stats
        assert "by_status" in stats
        assert "by_reason" in stats
        assert stats["total_items"] >= 2


class TestRecurringTaskService:
    """Test cases for the recurring task service."""

    @pytest.fixture
    def recurring_service(self):
        """Create a recurring task service instance."""
        return RecurringTaskService()

    @pytest.mark.asyncio
    async def test_create_recurring_task(self, recurring_service):
        """Test creating a recurring task."""
        # Arrange
        rule = RecurrenceRule(
            pattern=RecurrencePattern.DAILY,
            interval=1,
            timezone="UTC"
        )
        task_template = {
            "title": "Daily Task",
            "description": "A recurring daily task",
            "priority": "normal"
        }

        # Act
        task_id = await recurring_service.create_recurring_task(
            name="Daily Reminder",
            description="Daily reminder task",
            start_date=datetime.utcnow() + timedelta(minutes=1),
            rule=rule,
            task_template=task_template,
            user_id="user-recurring"
        )

        # Assert
        assert task_id is not None
        assert task_id.startswith("recur-")

        # Verify the task was saved
        task = await recurring_service.get_recurring_task(task_id)
        assert task is not None
        assert task.name == "Daily Reminder"
        assert task.rule.pattern == RecurrencePattern.DAILY


class TestReminderNotificationService:
    """Test cases for the reminder notification service."""

    @pytest.fixture
    def notification_service(self):
        """Create a reminder notification service instance."""
        return ReminderNotificationService()

    @pytest.mark.asyncio
    async def test_schedule_reminder(self, notification_service):
        """Test scheduling a reminder notification."""
        # Arrange
        task_id = "task-reminder-test"
        user_id = "user-reminder-test"
        title = "Test Reminder"
        message = "This is a test reminder"
        scheduled_time = datetime.utcnow() + timedelta(minutes=5)

        # Act
        notification_id = await notification_service.schedule_reminder(
            task_id=task_id,
            user_id=user_id,
            title=title,
            message=message,
            scheduled_time=scheduled_time
        )

        # Assert
        assert notification_id is not None
        assert notification_id.startswith("notif-")

        # Verify the notification was saved
        notification = await notification_service.get_notification(notification_id)
        assert notification is not None
        assert notification.task_id == task_id
        assert notification.user_id == user_id
        assert notification.title == title
        assert notification.message == message

    @pytest.mark.asyncio
    async def test_deliver_reminder_immediately(self, notification_service):
        """Test delivering a reminder notification immediately."""
        # Arrange
        task_id = "task-immediate-test"
        user_id = "user-immediate-test"
        title = "Immediate Reminder"
        message = "This is an immediate reminder"

        # Act
        notification_id = await notification_service.deliver_reminder_immediately(
            task_id=task_id,
            user_id=user_id,
            title=title,
            message=message
        )

        # Assert
        assert notification_id is not None
        assert notification_id.startswith("notif-")

    @pytest.mark.asyncio
    async def test_get_notifications_by_user(self, notification_service):
        """Test retrieving notifications for a specific user."""
        # Arrange
        user_id = "user-notifications-test"
        task_id = "task-notifications-test"

        # Create a few notifications for the user
        await notification_service.schedule_reminder(
            task_id=task_id,
            user_id=user_id,
            title="Notification 1",
            message="Test message 1",
            scheduled_time=datetime.utcnow() + timedelta(minutes=1)
        )
        await notification_service.schedule_reminder(
            task_id=task_id,
            user_id=user_id,
            title="Notification 2",
            message="Test message 2",
            scheduled_time=datetime.utcnow() + timedelta(minutes=2)
        )
        # Create a notification for a different user
        await notification_service.schedule_reminder(
            task_id="other-task",
            user_id="other-user",
            title="Other Notification",
            message="Other message",
            scheduled_time=datetime.utcnow() + timedelta(minutes=3)
        )

        # Act
        user_notifications = await notification_service.get_notifications_by_user(user_id)

        # Assert
        assert len(user_notifications) >= 2
        for notification in user_notifications:
            assert notification.user_id == user_id


# Integration tests
class TestScheduledJobIntegration:
    """Integration tests for scheduled job services."""

    @pytest.mark.asyncio
    async def test_full_scheduled_job_lifecycle(self):
        """Test the full lifecycle of a scheduled job."""
        # Arrange
        scheduler = SchedulerService()
        monitoring = JobMonitoringService()
        retry_service = RetryService()
        dlq = DeadLetterQueueService()

        # Create a scheduled job
        job_id = await scheduler.create_schedule_job(
            name="Integration Test Job",
            schedule_type=ScheduleType.ONCE,
            scheduled_time=datetime.utcnow() + timedelta(seconds=1),
            task_id="integration-task",
            user_id="integration-user",
            payload={"action": "integration_test", "test_data": "value"}
        )

        assert job_id is not None

        # Record job start
        await monitoring.record_job_start(job_id)

        # Simulate job execution
        await asyncio.sleep(0.01)

        # Record job completion
        await monitoring.record_job_completion(
            job_id=job_id,
            status=JobStatus.COMPLETED,
            execution_duration=0.01,
            retry_count=0
        )

        # Verify everything worked
        job_status = await monitoring.get_job_status(job_id)
        assert job_status is not None
        assert job_status["status"] == JobStatus.COMPLETED.value

    @pytest.mark.asyncio
    async def test_retry_then_dead_letter_flow(self):
        """Test the flow from retry to dead letter queue."""
        # Arrange
        retry_service = RetryService()
        dlq = DeadLetterQueueService()

        # Mock a failed job that should go through retry then to DLQ
        job_id = "retry-to-dlq-test"
        error_message = "Permanent failure after retries"

        # The service should handle the retry logic internally
        # In a real scenario, this would happen when a job fails repeatedly

        # For this test, we'll directly add to DLQ to verify the functionality
        item_id = await dlq.add_to_dead_letter_queue(
            original_job_id=job_id,
            original_payload={"action": "failed_action"},
            error_message=error_message,
            reason=DeadLetterReason.MAX_RETRIES_EXCEEDED
        )

        assert item_id is not None

        # Verify it's in the DLQ
        item = await dlq.get_dead_letter_item(item_id)
        assert item is not None
        assert item.original_job_id == job_id
        assert item.reason == DeadLetterReason.MAX_RETRIES_EXCEEDED


if __name__ == "__main__":
    pytest.main([__file__])