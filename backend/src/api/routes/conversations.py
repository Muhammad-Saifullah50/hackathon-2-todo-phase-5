"""Conversation API routes using Dapr state management.

This module provides REST endpoints for managing chatbot conversations
using Dapr's state management building block. All conversation state
is persisted via Dapr to PostgreSQL for secure and scalable storage.
"""

import logging
from typing import List

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from src.schemas.conversation import (
    ConversationCreateRequest,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationUpdateRequest,
)
from src.services.conversation_state_manager import conversation_state_manager_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


class MessageCreate(BaseModel):
    """Schema for creating a new message in a conversation."""

    content: str = Field(..., min_length=1, max_length=5000, description="Message content")
    role: str = Field(..., description="Message role (user or assistant)")


class MessageResponse(BaseModel):
    """Schema for message response."""

    id: str = Field(..., description="Message ID")
    role: str = Field(..., description="Message role")
    content: str = Field(..., description="Message content")
    timestamp: str = Field(..., description="Message timestamp")


class ConversationWithMessages(ConversationDetailResponse):
    """Extended conversation response with messages."""

    messages: List[MessageResponse] = Field(default_factory=list, description="Conversation messages")


@router.post(
    "",
    response_model=ConversationDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new conversation",
)
async def create_conversation(
    request: ConversationCreateRequest,
    user_id: str = Query(..., description="User ID from authentication"),
):
    """Create a new conversation using Dapr state management.

    The conversation is stored in the configured Dapr state store (PostgreSQL).
    Each conversation gets a unique ID and can be used for subsequent message exchanges.

    Args:
        request: Conversation creation data (optional title)
        user_id: ID of the user creating the conversation

    Returns:
        Created conversation details

    Raises:
        HTTPException: If conversation creation fails
    """
    try:
        conversation_id = await conversation_state_manager_service.create_conversation(
            user_id=user_id, title=request.title
        )
        # Get the created conversation to return full details
        conversation = await conversation_state_manager_service.get_conversation(
            conversation_id=conversation_id, user_id=user_id
        )
        if not conversation:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to retrieve created conversation",
            )
        return ConversationDetailResponse(
            id=conversation["id"],
            user_id=conversation["user_id"],
            title=conversation.get("title"),
            message_count=len(conversation.get("messages", [])),
            created_at=conversation["created_at"],
            updated_at=conversation["updated_at"],
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating conversation for user {user_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create conversation: {str(e)}",
        )


@router.get(
    "/{conversation_id}",
    response_model=ConversationWithMessages,
    summary="Get a conversation by ID",
)
async def get_conversation(
    conversation_id: str,
    user_id: str = Query(..., description="User ID from authentication"),
):
    """Retrieve a specific conversation using Dapr state management.

    The conversation includes all messages and is fetched from the Dapr state store.
    Access control ensures users can only retrieve their own conversations.

    Args:
        conversation_id: ID of the conversation to retrieve
        user_id: ID of the authenticated user

    Returns:
        Conversation details with all messages

    Raises:
        HTTPException: If conversation not found or access is denied
    """
    try:
        conversation = await conversation_state_manager_service.get_conversation(
            conversation_id=conversation_id, user_id=user_id
        )
        if not conversation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
        # Convert messages to response format
        messages = [
            MessageResponse(
                id=msg["id"],
                role=msg["role"],
                content=msg["content"],
                timestamp=msg["timestamp"],
            )
            for msg in conversation.get("messages", [])
        ]
        return ConversationWithMessages(
            id=conversation["id"],
            user_id=conversation["user_id"],
            title=conversation.get("title"),
            message_count=len(messages),
            created_at=conversation["created_at"],
            updated_at=conversation["updated_at"],
            messages=messages,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving conversation {conversation_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve conversation: {str(e)}",
        )


@router.put(
    "/{conversation_id}/title",
    response_model=ConversationDetailResponse,
    summary="Update conversation title",
)
async def update_conversation_title(
    conversation_id: str,
    request: ConversationUpdateRequest,
    user_id: str = Query(..., description="User ID from authentication"),
):
    """Update the title of a conversation using Dapr state management.

    The updated conversation is persisted via Dapr's state store.

    Args:
        conversation_id: ID of the conversation to update
        request: New title for the conversation
        user_id: ID of the authenticated user

    Returns:
        Updated conversation details

    Raises:
        HTTPException: If conversation not found or update fails
    """
    try:
        conversation = await conversation_state_manager_service.update_conversation_title(
            conversation_id=conversation_id, user_id=user_id, title=request.title
        )
        if not conversation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
        return ConversationDetailResponse(
            id=conversation["id"],
            user_id=conversation["user_id"],
            title=conversation["title"],
            message_count=len(conversation.get("messages", [])),
            created_at=conversation["created_at"],
            updated_at=conversation["updated_at"],
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Error updating conversation {conversation_id} title: {e}", exc_info=True
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update conversation title: {str(e)}",
        )


@router.post(
    "/{conversation_id}/messages",
    response_model=ConversationWithMessages,
    summary="Add a message to a conversation",
)
async def add_message(
    conversation_id: str,
    message: MessageCreate,
    user_id: str = Query(..., description="User ID from authentication"),
):
    """Add a new message to an existing conversation using Dapr state management.

    The message is appended to the conversation's message list and
    persisted via Dapr's state store.

    Args:
        conversation_id: ID of the conversation
        message: Message content and role
        user_id: ID of the authenticated user

    Returns:
        Updated conversation with all messages

    Raises:
        HTTPException: If conversation not found or message add fails
    """
    try:
        from src.models.message import MessageCreate

        conversation = await conversation_state_manager_service.add_message_to_conversation(
            conversation_id=conversation_id,
            user_id=user_id,
            message_data=MessageCreate(content=message.content, role=message.role),
        )
        if not conversation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
        # Convert messages to response format
        messages = [
            MessageResponse(
                id=msg["id"],
                role=msg["role"],
                content=msg["content"],
                timestamp=msg["timestamp"],
            )
            for msg in conversation.get("messages", [])
        ]
        return ConversationWithMessages(
            id=conversation["id"],
            user_id=conversation["user_id"],
            title=conversation.get("title"),
            message_count=len(messages),
            created_at=conversation["created_at"],
            updated_at=conversation["updated_at"],
            messages=messages,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error adding message to conversation {conversation_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to add message to conversation: {str(e)}",
        )


@router.delete(
    "/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation",
)
async def delete_conversation(
    conversation_id: str,
    user_id: str = Query(..., description="User ID from authentication"),
):
    """Delete a conversation using Dapr state management.

    The conversation is permanently removed from the Dapr state store.

    Args:
        conversation_id: ID of the conversation to delete
        user_id: ID of the authenticated user

    Raises:
        HTTPException: If conversation not found or deletion fails
    """
    try:
        success = await conversation_state_manager_service.delete_conversation(
            conversation_id=conversation_id, user_id=user_id
        )
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting conversation {conversation_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete conversation: {str(e)}",
        )
