"""Conversation state validation and error handling service.

This module provides comprehensive validation for conversation state operations,
ensuring data integrity and proper error handling for Dapr state management.
"""

import logging
import re
from typing import Dict, Any, Optional, List
from datetime import datetime

from fastapi import HTTPException, status
from pydantic import BaseModel, validator, ValidationError

logger = logging.getLogger(__name__)


class MessageValidationError(Exception):
    """Custom exception for message validation errors."""

    def __init__(self, message: str, field: Optional[str] = None):
        self.message = message
        self.field = field
        super().__init__(message)


class ConversationValidationError(Exception):
    """Custom exception for conversation validation errors."""

    def __init__(self, message: str, field: Optional[str] = None):
        self.message = message
        self.field = field
        super().__init__(message)


class MessageData(BaseModel):
    """Schema for validating message data."""

    content: str
    role: str
    timestamp: Optional[str] = None

    @validator("content")
    def validate_content(cls, v):
        """Validate message content."""
        if not v or not v.strip():
            raise ValueError("Message content cannot be empty")
        if len(v) > 10000:
            raise ValueError("Message content exceeds maximum length of 10000 characters")
        return v.strip()

    @validator("role")
    def validate_role(cls, v):
        """Validate message role."""
        valid_roles = ["user", "assistant", "system"]
        if v.lower() not in valid_roles:
            raise ValueError(f"Message role must be one of: {', '.join(valid_roles)}")
        return v.lower()


class ConversationData(BaseModel):
    """Schema for validating conversation data."""

    id: str
    user_id: str
    title: Optional[str] = None
    messages: List[MessageData] = []
    is_active: bool = True
    created_at: str
    updated_at: str

    @validator("id")
    def validate_id(cls, v):
        """Validate conversation ID."""
        if not v or not v.strip():
            raise ValueError("Conversation ID cannot be empty")
        return v

    @validator("user_id")
    def validate_user_id(cls, v):
        """Validate user ID."""
        if not v or not v.strip():
            raise ValueError("User ID cannot be empty")
        return v

    @validator("title")
    def validate_title(cls, v):
        """Validate conversation title."""
        if v is not None:
            v = v.strip()
            if not v:
                raise ValueError("Conversation title cannot be empty string")
            if len(v) > 200:
                raise ValueError("Conversation title exceeds maximum length of 200 characters")
        return v

    @validator("messages")
    def validate_messages(cls, v):
        """Validate messages list."""
        if v is None:
            return []
        if len(v) > 5000:
            raise ValueError("Conversation cannot contain more than 5000 messages")
        return v


class ConversationValidatorService:
    """Service for validating conversation state operations."""

    # Maximum limits for conversation state
    MAX_CONVERSATION_MESSAGES = 5000
    MAX_MESSAGE_CONTENT_LENGTH = 10000
    MAX_TITLE_LENGTH = 200
    MAX_MESSAGE_PER_MINUTE = 10  # Rate limiting for messages

    def __init__(self):
        """Initialize conversation validator service."""
        self._message_timestamps: Dict[str, List[datetime]] = {}

    def validate_conversation_data(
        self, conversation: Dict[str, Any], user_id: str
    ) -> ConversationData:
        """Validate conversation data structure and content.

        Args:
            conversation: Conversation data dictionary
            user_id: ID of the user requesting access

        Returns:
            Validated ConversationData object

        Raises:
            ConversationValidationError: If validation fails
        """
        try:
            # Validate ownership
            if conversation.get("user_id") != user_id:
                raise ConversationValidationError(
                    "User does not have permission to access this conversation",
                    field="user_id"
                )

            # Convert to pydantic model for validation
            validated = ConversationData(**conversation)

            # Additional validation for messages
            for msg in validated.messages:
                self._validate_message_content(msg.content)

            # Validate timestamps
            self._validate_timestamps(validated.created_at, validated.updated_at)

            return validated

        except ValidationError as e:
            # Convert pydantic validation errors to our custom exception
            errors = e.errors()
            error_msg = "; ".join([err["msg"] for err in errors])
            raise ConversationValidationError(
                f"Conversation validation failed: {error_msg}"
            )
        except ConversationValidationError:
            raise
        except Exception as e:
            logger.error(f"Unexpected validation error: {e}")
            raise ConversationValidationError(
                "Failed to validate conversation data"
            )

    def validate_message_data(
        self, content: str, role: str
    ) -> MessageData:
        """Validate message data.

        Args:
            content: Message content
            role: Message role

        Returns:
            Validated MessageData object

        Raises:
            MessageValidationError: If validation fails
        """
        try:
            validated = MessageData(
                content=content,
                role=role,
                timestamp=datetime.utcnow().isoformat()
            )
            return validated

        except ValidationError as e:
            errors = e.errors()
            error_msg = "; ".join([err["msg"] for err in errors])
            raise MessageValidationError(error_msg)
        except Exception as e:
            logger.error(f"Unexpected message validation error: {e}")
            raise MessageValidationError("Failed to validate message data")

    def validate_message_rate(
        self, conversation_id: str, user_id: str
    ) -> bool:
        """Validate message rate for rate limiting.

        Args:
            conversation_id: ID of the conversation
            user_id: ID of the user

        Returns:
            True if rate limit is not exceeded

        Raises:
            HTTPException: If rate limit is exceeded
        """
        now = datetime.utcnow()
        key = f"{user_id}:{conversation_id}"

        # Get recent message timestamps
        timestamps = self._message_timestamps.get(key, [])

        # Filter timestamps from the last minute
        one_minute_ago = datetime.now().timestamp() - 60
        recent_timestamps = [
            ts for ts in timestamps if ts.timestamp() > one_minute_ago
        ]

        # Check rate limit
        if len(recent_timestamps) >= self.MAX_MESSAGE_PER_MINUTE:
            logger.warning(
                f"Rate limit exceeded for user {user_id} on conversation {conversation_id}"
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Message rate limit exceeded. Maximum {self.MAX_MESSAGE_PER_MINUTE} messages per minute."
            )

        # Add current timestamp
        recent_timestamps.append(now)
        self._message_timestamps[key] = recent_timestamps

        return True

    def _validate_message_content(self, content: str) -> None:
        """Validate message content for security and policy.

        Args:
            content: Message content to validate

        Raises:
            MessageValidationError: If content violates policies
        """
        if not content or not content.strip():
            raise MessageValidationError("Message content cannot be empty")

        if len(content) > self.MAX_MESSAGE_CONTENT_LENGTH:
            raise MessageValidationError(
                f"Message content exceeds maximum length of {self.MAX_MESSAGE_CONTENT_LENGTH} characters"
            )

        # Check for potential script injection patterns
        dangerous_patterns = [
            r'<script[^>]*>.*?</script>',  # Script tags
            r'on\w+\s*=',  # Event handlers
            r'javascript:',  # JavaScript protocol
        ]

        for pattern in dangerous_patterns:
            if re.search(pattern, content, re.IGNORECASE):
                logger.warning(f"Blocked potentially dangerous message content")
                raise MessageValidationError(
                    "Message contains content that is not allowed"
                )

    def _validate_timestamps(self, created_at: str, updated_at: str) -> None:
        """Validate conversation timestamps.

        Args:
            created_at: Creation timestamp
            updated_at: Last update timestamp

        Raises:
            ConversationValidationError: If timestamps are invalid
        """
        try:
            created_dt = datetime.fromisoformat(created_at)
            updated_dt = datetime.fromisoformat(updated_at)

            if created_dt > updated_dt:
                raise ConversationValidationError(
                    "Creation timestamp cannot be after update timestamp",
                    field="timestamps"
                )

            # Check if timestamps are not too far in the future
            now = datetime.utcnow()
            future_threshold = now.replace(second=0, microsecond=0, minute=now.minute + 5)

            if created_dt > future_threshold:
                raise ConversationValidationError(
                    "Creation timestamp is too far in the future",
                    field="created_at"
                )

        except ValueError as e:
            raise ConversationValidationError(
                f"Invalid timestamp format: {str(e)}",
                field="timestamps"
            )

    def validate_conversation_size(self, conversation: Dict[str, Any]) -> None:
        """Validate conversation size limits.

        Args:
            conversation: Conversation data dictionary

        Raises:
            ConversationValidationError: If size exceeds limits
        """
        messages = conversation.get("messages", [])
        message_count = len(messages)

        if message_count > self.MAX_CONVERSATION_MESSAGES:
            raise ConversationValidationError(
                f"Conversation exceeds maximum message limit of {self.MAX_CONVERSATION_MESSAGES}",
                field="messages"
            )

        # Calculate approximate size
        total_size = sum(len(str(msg)) for msg in messages)
        max_size_mb = 10  # 10MB limit
        if total_size > max_size_mb * 1024 * 1024:
            raise ConversationValidationError(
                f"Conversation size exceeds maximum limit of {max_size_mb}MB",
                field="messages"
            )


# Global instance for dependency injection
conversation_validator_service = ConversationValidatorService()
