"""Test suite for conversation state management using Dapr.

This module tests the conversation state manager service with Dapr integration,
covering creation, retrieval, updates, deletion, validation, and error handling.
"""

import pytest
from datetime import datetime
from typing import Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException

from src.services.conversation_state_manager import ConversationStateManagerService
from src.services.conversation_validator import (
    ConversationValidatorService,
    ConversationValidationError,
    MessageValidationError,
)
from src.services.conversation_partitioner import ConversationPartitionerService
from src.services.concurrency_control import ConcurrencyControlService


class TestConversationStateManagerService:
    """Test cases for ConversationStateManagerService."""

    @pytest.fixture
    def mock_dapr_client(self):
        """Create a mock Dapr client."""
        client = AsyncMock()
        return client

    @pytest.fixture
    def conversation_manager(self, mock_dapr_client):
        """Create conversation state manager with mock client."""
        return ConversationStateManagerService(dapr_client=mock_dapr_client)

    @pytest.fixture
    def sample_conversation(self):
        """Create a sample conversation for testing."""
        return {
            "id": "test-conv-123",
            "user_id": "user-456",
            "title": "Test Conversation",
            "messages": [],
            "is_active": True,
            "created_at": "2024-01-01T00:00:00Z",
            "updated_at": "2024-01-01T00:00:00Z",
        }

    @pytest.mark.asyncio
    async def test_create_conversation_success(self, conversation_manager, mock_dapr_client):
        """Test successful conversation creation."""
        # Arrange
        mock_dapr_client.save_state.return_value = True
        user_id = "user-123"
        title = "Test Conversation"

        # Act
        conversation_id = await conversation_manager.create_conversation(
            user_id=user_id, title=title
        )

        # Assert
        assert conversation_id is not None
        assert isinstance(conversation_id, str)
        mock_dapr_client.save_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_conversation_success(
        self, conversation_manager, mock_dapr_client, sample_conversation
    ):
        """Test successful conversation retrieval."""
        # Arrange
        mock_dapr_client.get_state.return_value = sample_conversation
        conversation_id = "test-conv-123"
        user_id = "user-456"

        # Act
        result = await conversation_manager.get_conversation(
            conversation_id=conversation_id, user_id=user_id
        )

        # Assert
        assert result is not None
        assert result["id"] == conversation_id
        assert result["user_id"] == user_id

    @pytest.mark.asyncio
    async def test_get_conversation_not_found(self, conversation_manager, mock_dapr_client):
        """Test conversation retrieval when not found."""
        # Arrange
        mock_dapr_client.get_state.return_value = None
        conversation_id = "non-existent"
        user_id = "user-123"

        # Act
        result = await conversation_manager.get_conversation(
            conversation_id=conversation_id, user_id=user_id
        )

        # Assert
        assert result is None

    @pytest.mark.asyncio
    async def test_get_conversation_access_denied(
        self, conversation_manager, mock_dapr_client, sample_conversation
    ):
        """Test conversation retrieval with wrong user."""
        # Arrange
        sample_conversation["user_id"] = "different-user"
        mock_dapr_client.get_state.return_value = sample_conversation
        conversation_id = "test-conv-123"
        user_id = "user-456"

        # Act & Assert
        with pytest.raises(HTTPException) as exc_info:
            await conversation_manager.get_conversation(
                conversation_id=conversation_id, user_id=user_id
            )

        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_delete_conversation_success(
        self, conversation_manager, mock_dapr_client, sample_conversation
    ):
        """Test successful conversation deletion."""
        # Arrange
        mock_dapr_client.get_state.return_value = sample_conversation
        mock_dapr_client.delete_state.return_value = True
        conversation_id = "test-conv-123"
        user_id = "user-456"

        # Act
        result = await conversation_manager.delete_conversation(
            conversation_id=conversation_id, user_id=user_id
        )

        # Assert
        assert result is True
        mock_dapr_client.delete_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_add_message_to_conversation(
        self, conversation_manager, mock_dapr_client, sample_conversation
    ):
        """Test adding a message to conversation."""
        # Arrange
        mock_dapr_client.get_state.return_value = sample_conversation
        mock_dapr_client.save_state.return_value = True

        from src.models.message import MessageCreate

        message_data = MessageCreate(content="Test message", role="user")

        # Act
        result = await conversation_manager.add_message_to_conversation(
            conversation_id="test-conv-123", user_id="user-456", message_data=message_data
        )

        # Assert
        assert result is not None
        assert len(result["messages"]) == 1
        assert result["messages"][0]["content"] == "Test message"


class TestConversationValidatorService:
    """Test cases for ConversationValidatorService."""

    @pytest.fixture
    def validator(self):
        """Create conversation validator service."""
        return ConversationValidatorService()

    @pytest.fixture
    def valid_conversation(self):
        """Create a valid conversation for testing."""
        return {
            "id": "conv-123",
            "user_id": "user-456",
            "title": "Valid Title",
            "messages": [
                {"id": "msg-1", "role": "user", "content": "Hello", "timestamp": "2024-01-01T00:00:00Z"}
            ],
            "is_active": True,
            "created_at": "2024-01-01T00:00:00Z",
            "updated_at": "2024-01-01T01:00:00Z",
        }

    def test_validate_conversation_data_success(self, validator, valid_conversation):
        """Test successful conversation data validation."""
        # Act
        result = validator.validate_conversation_data(
            conversation=valid_conversation, user_id="user-456"
        )

        # Assert
        assert result is not None
        assert result.id == "conv-123"
        assert result.user_id == "user-456"

    def test_validate_conversation_data_wrong_user(self, validator, valid_conversation):
        """Test conversation validation with wrong user."""
        # Act & Assert
        with pytest.raises(ConversationValidationError) as exc_info:
            validator.validate_conversation_data(
                conversation=valid_conversation, user_id="wrong-user"
            )

        assert "permission" in str(exc_info.value).lower()

    def test_validate_message_data_success(self, validator):
        """Test successful message data validation."""
        # Act
        result = validator.validate_message_data(
            content="Test message", role="user"
        )

        # Assert
        assert result is not None
        assert result.content == "Test message"
        assert result.role == "user"

    def test_validate_message_data_invalid_role(self, validator):
        """Test message validation with invalid role."""
        # Act & Assert
        with pytest.raises(MessageValidationError) as exc_info:
            validator.validate_message_data(
                content="Test message", role="invalid_role"
            )

        assert "role" in str(exc_info.value).lower()

    def test_validate_message_data_empty_content(self, validator):
        """Test message validation with empty content."""
        # Act & Assert
        with pytest.raises(MessageValidationError):
            validator.validate_message_data(content="", role="user")

    def test_validate_message_rate_limit(self, validator):
        """Test message rate limiting."""
        # Act & Assert
        for _ in range(validator.MAX_MESSAGE_PER_MINUTE):
            validator.validate_message_rate("conv-123", "user-456")

        # Next message should raise rate limit error
        with pytest.raises(HTTPException) as exc_info:
            validator.validate_message_rate("conv-123", "user-456")

        assert exc_info.value.status_code == 429


class TestConversationPartitionerService:
    """Test cases for ConversationPartitionerService."""

    @pytest.fixture
    def mock_dapr_client(self):
        """Create a mock Dapr client."""
        client = AsyncMock()
        return client

    @pytest.fixture
    def partitioner(self, mock_dapr_client):
        """Create partitioner with mock client."""
        return ConversationPartitionerService(dapr_client=mock_dapr_client)

    @pytest.fixture
    def large_conversation(self):
        """Create a large conversation for partitioning."""
        messages = [
            {"id": f"msg-{i}", "role": "user", "content": f"Message {i}"}
            for i in range(150)
        ]
        return {
            "id": "conv-123",
            "user_id": "user-456",
            "messages": messages,
            "is_active": True,
            "created_at": "2024-01-01T00:00:00Z",
            "updated_at": "2024-01-01T00:00:00Z",
        }

    def test_should_partition_large_conversation(self, partitioner, large_conversation):
        """Test partitioning decision for large conversation."""
        # Act
        should_partition = partitioner.should_partition(large_conversation)

        # Assert
        assert should_partition is True

    def test_should_not_partition_small_conversation(self, partitioner):
        """Test partitioning decision for small conversation."""
        # Arrange
        small_conversation = {
            "id": "conv-123",
            "messages": [{"id": "msg-1", "role": "user", "content": "Hello"}],
        }

        # Act
        should_partition = partitioner.should_partition(small_conversation)

        # Assert
        assert should_partition is False


class TestConcurrencyControlService:
    """Test cases for ConcurrencyControlService."""

    @pytest.fixture
    def mock_dapr_client(self):
        """Create a mock Dapr client."""
        client = AsyncMock()
        return client

    @pytest.fixture
    def concurrency_control(self, mock_dapr_client):
        """Create concurrency control with mock client."""
        return ConcurrencyControlService(dapr_client=mock_dapr_client)

    def test_generate_etag(self, concurrency_control):
        """Test ETag generation."""
        # Arrange
        data = {"id": "conv-123", "user_id": "user-456", "messages": []}

        # Act
        etag1 = concurrency_control.generate_etag(data)
        etag2 = concurrency_control.generate_etag(data)

        # Assert
        assert etag1 is not None
        assert len(etag1) == 64  # SHA-256 hex length
        assert etag1 == etag2  # Same data should produce same ETag

    def test_generate_etag_different_data(self, concurrency_control):
        """Test ETag generation with different data."""
        # Arrange
        data1 = {"id": "conv-123", "user_id": "user-456"}
        data2 = {"id": "conv-123", "user_id": "user-789"}

        # Act
        etag1 = concurrency_control.generate_etag(data1)
        etag2 = concurrency_control.generate_etag(data2)

        # Assert
        assert etag1 != etag2  # Different data should produce different ETag

    @pytest.mark.asyncio
    async def test_get_with_etag_success(
        self, concurrency_control, mock_dapr_client
    ):
        """Test getting state with ETag."""
        # Arrange
        mock_dapr_client.get_state.return_value = {"id": "conv-123", "user_id": "user-456"}

        # Act
        state, etag = await concurrency_control.get_with_etag(
            store_name="postgres-statestore", key="conversation-conv-123"
        )

        # Assert
        assert state is not None
        assert etag is not None

    @pytest.mark.asyncio
    async def test_get_with_etag_not_found(
        self, concurrency_control, mock_dapr_client
    ):
        """Test getting non-existent state with ETag."""
        # Arrange
        mock_dapr_client.get_state.return_value = None

        # Act
        state, etag = await concurrency_control.get_with_etag(
            store_name="postgres-statestore", key="non-existent"
        )

        # Assert
        assert state is None
        assert etag is None