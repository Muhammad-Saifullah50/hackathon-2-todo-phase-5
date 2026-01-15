"""Conversation State Manager Service for Dapr state management integration."""

import json
import logging
from typing import Optional, Dict, Any, List
from datetime import datetime
from uuid import uuid4

from dapr.clients import DaprClient
from fastapi import HTTPException, status

from src.models.conversation import ConversationCreate
from src.models.message import MessageCreate, MessageRole
from src.models.task_event import EventType  # Importing EventType for consistency
from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class ConversationStateManagerService:
    """Service for managing conversation state using Dapr state management."""

    def __init__(self, dapr_client=None):
        """Initialize the conversation state manager service.

        Args:
            dapr_client: Optional Dapr client instance. If not provided, the global instance will be used.
        """
        self.dapr_client = dapr_client or dapr_service_client

    async def create_conversation(self, user_id: str, title: Optional[str] = None) -> str:
        """Create a new conversation and store it using Dapr state management.

        Args:
            user_id: ID of the user who owns the conversation
            title: Optional title for the conversation

        Returns:
            ID of the created conversation
        """
        conversation_id = str(uuid4())

        # Create the conversation object
        conversation = {
            "id": conversation_id,
            "user_id": user_id,
            "title": title,
            "messages": [],
            "is_active": True,
            "created_at": datetime.utcnow().isoformat(),
            "updated_at": datetime.utcnow().isoformat()
        }

        try:
            # Save conversation to Dapr state store
            success = await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=f"conversation-{conversation_id}",
                value=conversation
            )

            if success:
                logger.info(f"Conversation {conversation_id} created for user {user_id}")
                return conversation_id
            else:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to create conversation"
                )

        except Exception as e:
            logger.error(f"Error creating conversation for user {user_id}: {str(e)}")
            raise

    async def get_conversation(self, conversation_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a conversation from Dapr state management.

        Args:
            conversation_id: ID of the conversation to retrieve
            user_id: ID of the user requesting the conversation (for access validation)

        Returns:
            Conversation data or None if not found
        """
        try:
            # Retrieve conversation from Dapr state store
            state_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=f"conversation-{conversation_id}"
            )

            if state_data is None:
                logger.info(f"Conversation {conversation_id} not found")
                return None

            # Verify that the user has access to this conversation
            if state_data.get("user_id") != user_id:
                logger.warning(f"User {user_id} attempted to access conversation {conversation_id} owned by another user")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to this conversation"
                )

            return state_data

        except Exception as e:
            logger.error(f"Error retrieving conversation {conversation_id}: {str(e)}")
            raise

    async def add_message_to_conversation(
        self,
        conversation_id: str,
        user_id: str,
        message_data: MessageCreate
    ) -> Dict[str, Any]:
        """Add a message to an existing conversation using Dapr state management.

        Args:
            conversation_id: ID of the conversation to update
            user_id: ID of the user adding the message
            message_data: Message data to add

        Returns:
            Updated conversation data
        """
        try:
            # Retrieve existing conversation
            conversation = await self.get_conversation(conversation_id, user_id)
            if not conversation:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Conversation not found"
                )

            # Create message object
            role_value = message_data.role
            if hasattr(message_data.role, 'value'):
                role_value = message_data.role.value
            elif isinstance(message_data.role, str):
                role_value = message_data.role
            else:
                role_value = str(message_data.role)

            message = {
                "id": str(uuid4()),
                "role": role_value,
                "content": message_data.content,
                "timestamp": datetime.utcnow().isoformat()
            }

            # Add message to conversation
            conversation["messages"].append(message)
            conversation["updated_at"] = datetime.utcnow().isoformat()

            # Save updated conversation to Dapr state store
            success = await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=f"conversation-{conversation_id}",
                value=conversation
            )

            if success:
                logger.info(f"Message added to conversation {conversation_id}")
                return conversation
            else:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to update conversation"
                )

        except Exception as e:
            logger.error(f"Error adding message to conversation {conversation_id}: {str(e)}")
            raise

    async def update_conversation_title(
        self,
        conversation_id: str,
        user_id: str,
        title: str
    ) -> Dict[str, Any]:
        """Update the title of a conversation using Dapr state management.

        Args:
            conversation_id: ID of the conversation to update
            user_id: ID of the user updating the conversation
            title: New title for the conversation

        Returns:
            Updated conversation data
        """
        try:
            # Retrieve existing conversation
            conversation = await self.get_conversation(conversation_id, user_id)
            if not conversation:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Conversation not found"
                )

            # Update title
            conversation["title"] = title
            conversation["updated_at"] = datetime.utcnow().isoformat()

            # Save updated conversation to Dapr state store
            success = await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=f"conversation-{conversation_id}",
                value=conversation
            )

            if success:
                logger.info(f"Title updated for conversation {conversation_id}")
                return conversation
            else:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to update conversation"
                )

        except Exception as e:
            logger.error(f"Error updating conversation {conversation_id} title: {str(e)}")
            raise

    async def deactivate_conversation(
        self,
        conversation_id: str,
        user_id: str
    ) -> Dict[str, Any]:
        """Deactivate a conversation using Dapr state management.

        Args:
            conversation_id: ID of the conversation to deactivate
            user_id: ID of the user deactivating the conversation

        Returns:
            Updated conversation data
        """
        try:
            # Retrieve existing conversation
            conversation = await self.get_conversation(conversation_id, user_id)
            if not conversation:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Conversation not found"
                )

            # Update conversation status
            conversation["is_active"] = False
            conversation["updated_at"] = datetime.utcnow().isoformat()

            # Save updated conversation to Dapr state store
            success = await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=f"conversation-{conversation_id}",
                value=conversation
            )

            if success:
                logger.info(f"Conversation {conversation_id} deactivated")
                return conversation
            else:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to update conversation"
                )

        except Exception as e:
            logger.error(f"Error deactivating conversation {conversation_id}: {str(e)}")
            raise

    async def delete_conversation(self, conversation_id: str, user_id: str) -> bool:
        """Delete a conversation from Dapr state management.

        Args:
            conversation_id: ID of the conversation to delete
            user_id: ID of the user deleting the conversation

        Returns:
            True if the conversation was deleted successfully
        """
        try:
            # Verify the user has access to this conversation
            conversation = await self.get_conversation(conversation_id, user_id)
            if not conversation:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Conversation not found"
                )

            # Delete conversation from Dapr state store
            success = await self.dapr_client.delete_state(
                store_name="postgres-statestore",
                key=f"conversation-{conversation_id}"
            )

            if success:
                logger.info(f"Conversation {conversation_id} deleted")
                return True
            else:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to delete conversation"
                )

        except Exception as e:
            logger.error(f"Error deleting conversation {conversation_id}: {str(e)}")
            raise

    async def list_user_conversations(self, user_id: str) -> List[Dict[str, Any]]:
        """List all conversations for a user (this would typically use a query against the state store
        if the store supports it, or would need to iterate through keys).

        Args:
            user_id: ID of the user whose conversations to list

        Returns:
            List of conversations for the user
        """
        # Note: This is a simplified implementation.
        # In a real-world scenario, you'd want to use a state store that supports queries
        # or maintain an index of user conversations separately.
        logger.warning("Listing all conversations requires iterating through state store keys, which may not be efficient.")
        return []


# Global instance for dependency injection
conversation_state_manager_service = ConversationStateManagerService()