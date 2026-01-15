"""Conversation state partitioning service for scalability.

This module provides partitioning logic for conversation state storage,
allowing conversations to be distributed across multiple state keys
for improved performance and scalability in high-traffic scenarios.
"""

import hashlib
import json
import logging
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime

from dapr.clients import DaprClient
from dapr.clients.exceptions import DaprInternalError
from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class ConversationPartitionerService:
    """Service for partitioning conversation state for scalability.

    This service implements partitioning strategies to distribute
    conversation state across multiple keys, improving:
    - Performance: Smaller state entries load faster
    - Scalability: Reduced contention on hot conversations
    - Memory efficiency: Better caching behavior

    Partitioning Strategies:
    1. Message Chunks: Split large conversations into message chunks
    2. Time-based: Partition messages by time periods
    3. Metadata vs Content: Separate metadata from message content
    """

    # Partitioning configuration
    MESSAGES_PER_CHUNK = 50  # Number of messages per chunk
    MAX_MESSAGES_BEFORE_PARTITION = 100  # Threshold for enabling partitioning
    CHUNK_KEY_TEMPLATE = "conversation-{conversation_id}-chunk-{chunk_index}"
    METADATA_KEY_TEMPLATE = "conversation-{conversation_id}-metadata"

    def __init__(self, dapr_client=None):
        """Initialize conversation partitioner service.

        Args:
            dapr_client: Optional Dapr client instance
        """
        self.dapr_client = dapr_client or dapr_service_client

    async def should_partition(self, conversation: Dict[str, Any]) -> bool:
        """Determine if a conversation should be partitioned.

        Args:
            conversation: Conversation data dictionary

        Returns:
            True if conversation exceeds partitioning threshold
        """
        message_count = len(conversation.get("messages", []))
        return message_count >= self.MAX_MESSAGES_BEFORE_PARTITION

    async def partition_conversation(
        self, conversation_id: str, user_id: str
    ) -> Dict[str, Any]:
        """Partition a conversation into multiple state entries.

        This splits large conversations into metadata and message chunks.

        Args:
            conversation_id: ID of the conversation to partition
            user_id: ID of the user owning the conversation

        Returns:
            Partitioned conversation structure with chunk references

        Raises:
            HTTPException: If partitioning fails
        """
        try:
            # Get current conversation
            conversation = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=f"conversation-{conversation_id}"
            )

            if not conversation:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Conversation not found"
                )

            if conversation.get("user_id") != user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to this conversation"
                )

            messages = conversation.get("messages", [])

            # Create metadata entry (conversation without messages)
            metadata = {
                "id": conversation["id"],
                "user_id": conversation["user_id"],
                "title": conversation.get("title"),
                "is_active": conversation.get("is_active", True),
                "created_at": conversation["created_at"],
                "updated_at": conversation["updated_at"],
                "is_partitioned": True,
                "message_count": len(messages),
                "chunk_count": 0,
                "chunk_keys": [],
            }

            # Partition messages into chunks
            chunk_keys = []
            for i in range(0, len(messages), self.MESSAGES_PER_CHUNK):
                chunk_index = i // self.MESSAGES_PER_CHUNK
                chunk_messages = messages[i:i + self.MESSAGES_PER_CHUNK]

                chunk_key = self.CHUNK_KEY_TEMPLATE.format(
                    conversation_id=conversation_id,
                    chunk_index=chunk_index
                )
                chunk_data = {
                    "conversation_id": conversation_id,
                    "chunk_index": chunk_index,
                    "messages": chunk_messages,
                    "created_at": datetime.utcnow().isoformat(),
                }

                # Save chunk
                await self.dapr_client.save_state(
                    store_name="postgres-statestore",
                    key=chunk_key,
                    value=chunk_data
                )
                chunk_keys.append(chunk_key)

            # Update metadata with chunk references
            metadata["chunk_count"] = len(chunk_keys)
            metadata["chunk_keys"] = chunk_keys

            # Save metadata
            await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=self.METADATA_KEY_TEMPLATE.format(conversation_id=conversation_id),
                value=metadata
            )

            # Delete original full conversation to free space
            await self.dapr_client.delete_state(
                store_name="postgres-statestore",
                key=f"conversation-{conversation_id}"
            )

            logger.info(
                f"Conversation {conversation_id} partitioned into {len(chunk_keys)} chunks"
            )

            return metadata

        except HTTPException:
            raise
        except DaprInternalError as e:
            logger.error(f"Dapr error partitioning conversation: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to partition conversation: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error partitioning conversation: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to partition conversation"
            )

    async def get_partitioned_conversation(
        self, conversation_id: str, user_id: str
    ) -> Optional[Dict[str, Any]]:
        """Retrieve a partitioned conversation, assembling chunks.

        Args:
            conversation_id: ID of the partitioned conversation
            user_id: ID of the user requesting the conversation

        Returns:
            Assembled conversation with all messages, or None if not found
        """
        try:
            # Get metadata
            metadata_key = self.METADATA_KEY_TEMPLATE.format(
                conversation_id=conversation_id
            )
            metadata = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=metadata_key
            )

            if not metadata:
                # Try non-partitioned format for backward compatibility
                return await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=f"conversation-{conversation_id}"
                )

            # Verify ownership
            if metadata.get("user_id") != user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to this conversation"
                )

            # Load all chunks
            messages = []
            chunk_keys = metadata.get("chunk_keys", [])

            for chunk_key in sorted(
                chunk_keys,
                key=lambda k: int(k.split("-chunk-")[-1])
            ):
                chunk_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=chunk_key
                )
                if chunk_data:
                    messages.extend(chunk_data.get("messages", []))

            # Assemble full conversation
            assembled_conversation = {
                "id": metadata["id"],
                "user_id": metadata["user_id"],
                "title": metadata.get("title"),
                "messages": messages,
                "is_active": metadata.get("is_active", True),
                "created_at": metadata["created_at"],
                "updated_at": metadata["updated_at"],
                "message_count": len(messages),
                "is_partitioned": True,
            }

            return assembled_conversation

        except HTTPException:
            raise
        except DaprInternalError as e:
            logger.error(f"Dapr error retrieving partitioned conversation: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve conversation: {str(e)}"
            )
        except Exception as e:
            logger.error(
                f"Unexpected error retrieving partitioned conversation: {e}",
                exc_info=True
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to retrieve conversation"
            )

    async def add_message_to_partitioned(
        self,
        conversation_id: str,
        user_id: str,
        message: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Add a message to a partitioned conversation.

        Args:
            conversation_id: ID of the conversation
            user_id: ID of the user
            message: Message data to add

        Returns:
            Updated conversation

        Raises:
            HTTPException: If operation fails
        """
        try:
            # Get metadata
            metadata_key = self.METADATA_KEY_TEMPLATE.format(
                conversation_id=conversation_id
            )
            metadata = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=metadata_key
            )

            if not metadata:
                # Not partitioned, fall back to regular conversation
                return None

            # Verify ownership
            if metadata.get("user_id") != user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to this conversation"
                )

            # Get last chunk and add message
            chunk_keys = metadata.get("chunk_keys", [])
            if not chunk_keys:
                # Create first chunk
                new_chunk_key = self.CHUNK_KEY_TEMPLATE.format(
                    conversation_id=conversation_id,
                    chunk_index=0
                )
                chunk_data = {
                    "conversation_id": conversation_id,
                    "chunk_index": 0,
                    "messages": [message],
                    "created_at": datetime.utcnow().isoformat(),
                }
                chunk_keys.append(new_chunk_key)
            else:
                # Get last chunk
                last_chunk_key = max(
                    chunk_keys,
                    key=lambda k: int(k.split("-chunk-")[-1])
                )
                chunk_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=last_chunk_key
                )

                messages = chunk_data.get("messages", [])

                if len(messages) >= self.MESSAGES_PER_CHUNK:
                    # Create new chunk
                    new_chunk_index = len(chunk_keys)
                    new_chunk_key = self.CHUNK_KEY_TEMPLATE.format(
                        conversation_id=conversation_id,
                        chunk_index=new_chunk_index
                    )
                    chunk_data = {
                        "conversation_id": conversation_id,
                        "chunk_index": new_chunk_index,
                        "messages": [message],
                        "created_at": datetime.utcnow().isoformat(),
                    }
                    chunk_keys.append(new_chunk_key)
                else:
                    # Add to existing chunk
                    messages.append(message)
                    chunk_data["messages"] = messages

                # Save updated chunk
                await self.dapr_client.save_state(
                    store_name="postgres-statestore",
                    key=last_chunk_key if len(messages) <= self.MESSAGES_PER_CHUNK else new_chunk_key,
                    value=chunk_data
                )

            # Update metadata
            metadata["message_count"] += 1
            metadata["chunk_count"] = len(chunk_keys)
            metadata["chunk_keys"] = chunk_keys
            metadata["updated_at"] = datetime.utcnow().isoformat()

            await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=metadata_key,
                value=metadata
            )

            logger.info(f"Message added to partitioned conversation {conversation_id}")

            return await self.get_partitioned_conversation(
                conversation_id=conversation_id,
                user_id=user_id
            )

        except HTTPException:
            raise
        except DaprInternalError as e:
            logger.error(f"Dapr error adding message to partitioned conversation: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to add message: {str(e)}"
            )
        except Exception as e:
            logger.error(
                f"Unexpected error adding message to partitioned conversation: {e}",
                exc_info=True
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to add message"
            )

    async def delete_partitioned_conversation(
        self, conversation_id: str, user_id: str
    ) -> bool:
        """Delete a partitioned conversation and all its chunks.

        Args:
            conversation_id: ID of the conversation to delete
            user_id: ID of the user

        Returns:
            True if deletion was successful

        Raises:
            HTTPException: If operation fails
        """
        try:
            # Get metadata
            metadata_key = self.METADATA_KEY_TEMPLATE.format(
                conversation_id=conversation_id
            )
            metadata = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=metadata_key
            )

            if not metadata:
                # Not partitioned, try non-partitioned format
                success = await self.dapr_client.delete_state(
                    store_name="postgres-statestore",
                    key=f"conversation-{conversation_id}"
                )
                return success

            # Verify ownership
            if metadata.get("user_id") != user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to this conversation"
                )

            # Delete all chunks
            chunk_keys = metadata.get("chunk_keys", [])
            for chunk_key in chunk_keys:
                await self.dapr_client.delete_state(
                    store_name="postgres-statestore",
                    key=chunk_key
                )

            # Delete metadata
            await self.dapr_client.delete_state(
                store_name="postgres-statestore",
                key=metadata_key
            )

            logger.info(
                f"Partitioned conversation {conversation_id} deleted with {len(chunk_keys)} chunks"
            )

            return True

        except HTTPException:
            raise
        except DaprInternalError as e:
            logger.error(f"Dapr error deleting partitioned conversation: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to delete conversation: {str(e)}"
            )
        except Exception as e:
            logger.error(
                f"Unexpected error deleting partitioned conversation: {e}",
                exc_info=True
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to delete conversation"
            )


# Global instance for dependency injection
conversation_partitioner_service = ConversationPartitionerService()
