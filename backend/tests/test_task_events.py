"""Test suite for task event publishing and subscribing functionality."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from datetime import datetime, timezone

from src.services.task_event_publisher import TaskEventPublisherService, EventType
from src.services.task_event_subscriber import TaskEventSubscriberService
from src.models.task_event import TaskEventCreate, EventType as ModelEventType


@pytest.fixture
def mock_dapr_client():
    """Mock Dapr client for testing."""
    with patch('src.services.task_event_publisher.DaprClient') as mock:
        mock_instance = AsyncMock()
        mock.return_value.__enter__.return_value = mock_instance
        mock.return_value.return_value = mock_instance
        yield mock_instance


@pytest.fixture
def task_event_publisher(mock_dapr_client):
    """Create a TaskEventPublisherService instance with mocked dependencies."""
    publisher = TaskEventPublisherService()
    publisher._dapr_client = mock_dapr_client
    return publisher


@pytest.fixture
def task_event_subscriber():
    """Create a TaskEventSubscriberService instance."""
    subscriber = TaskEventSubscriberService()
    return subscriber


class TestTaskEventPublisherService:
    """Test cases for TaskEventPublisherService."""

    @pytest.mark.asyncio
    async def test_publish_task_created_event(self, task_event_publisher, mock_dapr_client):
        """Test publishing a task created event."""
        # Arrange
        task_id = "test-task-id"
        user_id = "test-user-id"
        task_data = {
            "id": task_id,
            "title": "Test Task",
            "description": "Test Description",
            "status": "pending"
        }

        # Act
        result = await task_event_publisher.publish_task_created_event(
            task_id=task_id,
            user_id=user_id,
            task_data=task_data
        )

        # Assert
        assert result is True
        mock_dapr_client.publish_event_async.assert_called_once()

        # Check the call arguments
        call_args = mock_dapr_client.publish_event_async.call_args
        assert call_args[1]['pubsub_name'] == "kafka-pubsub"
        assert call_args[1]['topic_name'] == "task-events"

        # Verify the published data contains expected fields
        published_data = call_args[1]['data']
        assert '"task_id": "test-task-id"' in published_data
        assert '"event_type": "created"' in published_data
        assert '"user_id": "test-user-id"' in published_data

    @pytest.mark.asyncio
    async def test_publish_task_updated_event(self, task_event_publisher, mock_dapr_client):
        """Test publishing a task updated event."""
        # Arrange
        task_id = "test-task-id"
        user_id = "test-user-id"
        task_data = {
            "id": task_id,
            "title": "Updated Task",
            "status": "completed"
        }

        # Act
        result = await task_event_publisher.publish_task_updated_event(
            task_id=task_id,
            user_id=user_id,
            task_data=task_data
        )

        # Assert
        assert result is True
        mock_dapr_client.publish_event_async.assert_called_once()

        # Check the call arguments
        call_args = mock_dapr_client.publish_event_async.call_args
        assert call_args[1]['topic_name'] == "task-events"

        # Verify the published data contains expected fields
        published_data = call_args[1]['data']
        assert '"event_type": "updated"' in published_data

    @pytest.mark.asyncio
    async def test_publish_task_deleted_event(self, task_event_publisher, mock_dapr_client):
        """Test publishing a task deleted event."""
        # Arrange
        task_id = "test-task-id"
        user_id = "test-user-id"
        task_data = {
            "id": task_id,
            "title": "Deleted Task"
        }

        # Act
        result = await task_event_publisher.publish_task_deleted_event(
            task_id=task_id,
            user_id=user_id,
            task_data=task_data
        )

        # Assert
        assert result is True
        mock_dapr_client.publish_event_async.assert_called_once()

        # Check the call arguments
        call_args = mock_dapr_client.publish_event_async.call_args
        assert call_args[1]['topic_name'] == "task-events"

        # Verify the published data contains expected fields
        published_data = call_args[1]['data']
        assert '"event_type": "deleted"' in published_data

    @pytest.mark.asyncio
    async def test_publish_task_event(self, task_event_publisher, mock_dapr_client):
        """Test publishing a generic task event."""
        # Arrange
        task_id = "test-task-id"
        user_id = "test-user-id"
        event_type = EventType.CREATED
        payload = {"custom_field": "custom_value"}

        # Act
        result = await task_event_publisher.publish_task_event(
            task_id=task_id,
            event_type=event_type,
            user_id=user_id,
            payload=payload
        )

        # Assert
        assert result is True
        mock_dapr_client.publish_event_async.assert_called_once()

    @pytest.mark.asyncio
    async def test_publish_task_event_failure_handling(self, task_event_publisher, mock_dapr_client):
        """Test handling of failure when publishing a task event."""
        # Arrange
        mock_dapr_client.publish_event_async.side_effect = Exception("Network error")
        task_id = "test-task-id"
        user_id = "test-user-id"
        event_type = EventType.CREATED
        payload = {"custom_field": "custom_value"}

        # Act & Assert
        with pytest.raises(Exception):
            await task_event_publisher.publish_task_event(
                task_id=task_id,
                event_type=event_type,
                user_id=user_id,
                payload=payload
            )


class TestTaskEventSubscriberService:
    """Test cases for TaskEventSubscriberService."""

    def test_register_event_handler(self, task_event_subscriber):
        """Test registering an event handler."""
        # Arrange
        async def mock_handler(event_data):
            return None

        # Act
        task_event_subscriber.register_event_handler(EventType.CREATED.value, mock_handler)

        # Assert
        assert EventType.CREATED.value in task_event_subscriber._event_handlers
        assert task_event_subscriber._event_handlers[EventType.CREATED.value] == mock_handler

    @pytest.mark.asyncio
    async def test_handle_task_event_with_registered_handler(self, task_event_subscriber):
        """Test handling a task event with a registered handler."""
        # Arrange
        event_data = {
            "id": "event-id",
            "task_id": "task-id",
            "event_type": EventType.CREATED.value,
            "user_id": "user-id",
            "payload": {"title": "Test Task"},
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

        # Create a mock handler
        mock_handler = AsyncMock(return_value=None)
        task_event_subscriber.register_event_handler(EventType.CREATED.value, mock_handler)

        # Act
        await task_event_subscriber.handle_task_event(event_data)

        # Assert
        mock_handler.assert_called_once_with(event_data)

    @pytest.mark.asyncio
    async def test_handle_task_event_with_no_handler(self, task_event_subscriber):
        """Test handling a task event when no handler is registered."""
        # Arrange
        event_data = {
            "id": "event-id",
            "task_id": "task-id",
            "event_type": "unknown_event_type",
            "user_id": "user-id",
            "payload": {"title": "Test Task"},
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

        # Act & Assert - should not raise an error even with no handler
        await task_event_subscriber.handle_task_event(event_data)

    @pytest.mark.asyncio
    async def test_handle_task_event_with_handler_error(self, task_event_subscriber):
        """Test handling a task event when the handler raises an error."""
        # Arrange
        event_data = {
            "id": "event-id",
            "task_id": "task-id",
            "event_type": EventType.CREATED.value,
            "user_id": "user-id",
            "payload": {"title": "Test Task"},
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

        # Create a mock handler that raises an exception
        mock_handler = AsyncMock(side_effect=Exception("Handler error"))
        task_event_subscriber.register_event_handler(EventType.CREATED.value, mock_handler)

        # Act & Assert - should propagate the exception
        with pytest.raises(Exception):
            await task_event_subscriber.handle_task_event(event_data)

    def test_get_subscriptions(self, task_event_subscriber):
        """Test getting subscription configurations."""
        # Act
        subscriptions = task_event_subscriber.get_subscriptions()

        # Assert
        assert len(subscriptions) == 1
        assert subscriptions[0]['pubsubname'] == 'kafka-pubsub'
        assert subscriptions[0]['topic'] == 'task-events'
        assert subscriptions[0]['route'] == '/task-events'


class TestIntegrationTaskEventFlow:
    """Integration tests for the task event flow."""

    @pytest.mark.asyncio
    async def test_full_task_event_flow(self, task_event_publisher, task_event_subscriber):
        """Test a full flow: publish event -> handle event."""
        # Arrange
        received_events = []

        async def capture_event(event_data):
            received_events.append(event_data)

        # Register handler for created events
        task_event_subscriber.register_event_handler(EventType.CREATED.value, capture_event)

        # Act: Publish a task created event
        task_id = "integration-test-task"
        user_id = "integration-test-user"
        task_data = {"id": task_id, "title": "Integration Test Task"}

        await task_event_publisher.publish_task_created_event(
            task_id=task_id,
            user_id=user_id,
            task_data=task_data
        )

        # Simulate handling the event (in a real scenario, this would be triggered by Dapr)
        event_payload = {
            "id": "event-id",
            "task_id": task_id,
            "event_type": EventType.CREATED.value,
            "user_id": user_id,
            "payload": task_data,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

        await task_event_subscriber.handle_task_event(event_payload)

        # Assert
        assert len(received_events) == 1
        assert received_events[0]["task_id"] == task_id
        assert received_events[0]["user_id"] == user_id
        assert received_events[0]["event_type"] == EventType.CREATED.value


class TestTaskEventModels:
    """Test cases for task event models."""

    def test_task_event_create_model(self):
        """Test TaskEventCreate model."""
        # Arrange
        task_id = "test-task-id"
        event_type = ModelEventType.CREATED
        user_id = "test-user-id"
        payload = {"title": "Test Task", "description": "Test Description"}

        # Act
        event_create = TaskEventCreate(
            task_id=task_id,
            event_type=event_type,
            user_id=user_id,
            payload=payload
        )

        # Assert
        assert event_create.task_id == task_id
        assert event_create.event_type == event_type
        assert event_create.user_id == user_id
        assert event_create.payload == payload

    def test_event_type_enum_values(self):
        """Test EventType enum values."""
        assert ModelEventType.CREATED.value == "created"
        assert ModelEventType.UPDATED.value == "updated"
        assert ModelEventType.DELETED.value == "deleted"


# Performance and stress tests
class TestTaskEventPerformance:
    """Performance tests for task event functionality."""

    @pytest.mark.asyncio
    async def test_publish_many_events(self, task_event_publisher, mock_dapr_client):
        """Test performance when publishing many events."""
        # Arrange
        events_count = 100

        # Act
        start_time = asyncio.get_event_loop().time()

        tasks = []
        for i in range(events_count):
            task = task_event_publisher.publish_task_created_event(
                task_id=f"task-{i}",
                user_id=f"user-{i}",
                task_data={"id": f"task-{i}", "title": f"Task {i}"}
            )
            tasks.append(task)

        await asyncio.gather(*tasks)

        end_time = asyncio.get_event_loop().time()

        # Assert - should complete within reasonable time
        duration = end_time - start_time
        assert duration < 5.0  # Should complete in under 5 seconds

        # Verify all events were published
        assert mock_dapr_client.publish_event_async.call_count == events_count


if __name__ == "__main__":
    pytest.main([__file__])