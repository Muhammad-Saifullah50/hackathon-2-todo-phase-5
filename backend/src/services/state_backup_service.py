"""Conversation state backup and recovery service.

This module provides backup and recovery mechanisms for conversation state,
ensuring data safety and the ability to restore from previous versions.
"""

import json
import logging
from typing import Dict, Any, List, Optional
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from dapr.clients.exceptions import DaprInternalError
from fastapi import HTTPException, status
from pydantic import BaseModel

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class BackupMetadata(BaseModel):
    """Metadata for a backup."""

    backup_id: str
    conversation_id: str
    user_id: str
    created_at: str
    message_count: int
    backup_reason: Optional[str] = None


class StateBackupService:
    """Service for backing up and recovering conversation state.

    This service provides:
    - Manual backups triggered by users
    - Automatic backups before destructive operations
    - Version history for conversations
    - Recovery from previous states
    - Backup expiration and cleanup
    """

    # Configuration
    BACKUP_KEY_TEMPLATE = "conversation-{conversation_id}-backup-{backup_id}"
    BACKUP_INDEX_KEY_TEMPLATE = "conversation-{conversation_id}-backups"
    MAX_BACKUPS_PER_CONVERSATION = 10
    BACKUP_RETENTION_DAYS = 30
    AUTO_BACKUP_THRESHOLD = 50  # Auto-backup after this many messages

    def __init__(self, dapr_client=None):
        """Initialize state backup service.

        Args:
            dapr_client: Optional Dapr client instance
        """
        self.dapr_client = dapr_client or dapr_service_client
        self._backup_index: Dict[str, List[str]] = {}

    async def create_backup(
        self,
        conversation_id: str,
        user_id: str,
        reason: Optional[str] = None
    ) -> str:
        """Create a backup of the current conversation state.

        Args:
            conversation_id: ID of the conversation to backup
            user_id: ID of the user owning the conversation
            reason: Optional reason for the backup

        Returns:
            Backup ID

        Raises:
            HTTPException: If backup creation fails
        """
        try:
            # Get current conversation state
            conversation_key = f"conversation-{conversation_id}"
            conversation = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=conversation_key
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

            # Create backup ID
            backup_id = str(uuid4())

            # Create backup with metadata
            backup_data = {
                "backup_id": backup_id,
                "conversation_id": conversation_id,
                "user_id": user_id,
                "conversation": conversation,
                "created_at": datetime.utcnow().isoformat(),
                "message_count": len(conversation.get("messages", [])),
                "backup_reason": reason or "Manual backup",
            }

            # Save backup
            backup_key = self.BACKUP_KEY_TEMPLATE.format(
                conversation_id=conversation_id,
                backup_id=backup_id
            )
            await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=backup_key,
                value=backup_data
            )

            # Update backup index
            await self._update_backup_index(conversation_id, backup_id, user_id)

            logger.info(
                f"Backup {backup_id} created for conversation {conversation_id}"
            )

            return backup_id

        except HTTPException:
            raise
        except DaprInternalError as e:
            logger.error(f"Dapr error creating backup: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create backup: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error creating backup: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create backup"
            )

    async def get_backups(
        self, conversation_id: str, user_id: str
    ) -> List[Dict[str, Any]]:
        """List all backups for a conversation.

        Args:
            conversation_id: ID of the conversation
            user_id: ID of the user

        Returns:
            List of backup metadata

        Raises:
            HTTPException: If operation fails
        """
        try:
            # Get backup index
            index_key = self.BACKUP_INDEX_KEY_TEMPLATE.format(
                conversation_id=conversation_id
            )
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            if not index_data:
                return []

            # Verify ownership
            if index_data.get("user_id") != user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to this conversation"
                )

            # Get all backup metadata
            backup_ids = index_data.get("backups", [])
            backups = []

            for backup_id in backup_ids:
                backup_key = self.BACKUP_KEY_TEMPLATE.format(
                    conversation_id=conversation_id,
                    backup_id=backup_id
                )
                backup = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=backup_key
                )
                if backup:
                    backups.append({
                        "backup_id": backup["backup_id"],
                        "created_at": backup["created_at"],
                        "message_count": backup["message_count"],
                        "backup_reason": backup["backup_reason"],
                    })

            # Sort by creation date (newest first)
            backups.sort(
                key=lambda b: b["created_at"], reverse=True
            )

            return backups

        except HTTPException:
            raise
        except DaprInternalError as e:
            logger.error(f"Dapr error getting backups: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve backups: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error getting backups: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to retrieve backups"
            )

    async def restore_backup(
        self,
        conversation_id: str,
        backup_id: str,
        user_id: str,
        create_before_restore: bool = False
    ) -> Dict[str, Any]:
        """Restore conversation from a backup.

        Args:
            conversation_id: ID of the conversation to restore
            backup_id: ID of the backup to restore
            user_id: ID of the user
            create_before_restore: If True, create a backup before restoring

        Returns:
            Restored conversation

        Raises:
            HTTPException: If restoration fails
        """
        try:
            # Get current conversation state for backup before restore
            if create_before_restore:
                conversation_key = f"conversation-{conversation_id}"
                current = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=conversation_key
                )
                if current:
                    await self.create_backup(
                        conversation_id=conversation_id,
                        user_id=user_id,
                        reason="Pre-restore backup"
                    )

            # Get backup
            backup_key = self.BACKUP_KEY_TEMPLATE.format(
                conversation_id=conversation_id,
                backup_id=backup_id
            )
            backup_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=backup_key
            )

            if not backup_data:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Backup not found"
                )

            # Verify ownership
            if backup_data.get("user_id") != user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to this backup"
                )

            # Restore conversation from backup
            conversation = backup_data.get("conversation")
            if not conversation:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid backup data"
                )

            # Update restored timestamp
            conversation["updated_at"] = datetime.utcnow().isoformat()

            # Save restored conversation
            await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=f"conversation-{conversation_id}",
                value=conversation
            )

            logger.info(
                f"Conversation {conversation_id} restored from backup {backup_id}"
            )

            return conversation

        except HTTPException:
            raise
        except DaprInternalError as e:
            logger.error(f"Dapr error restoring backup: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to restore backup: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error restoring backup: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to restore backup"
            )

    async def delete_backup(
        self, conversation_id: str, backup_id: str, user_id: str
    ) -> bool:
        """Delete a specific backup.

        Args:
            conversation_id: ID of the conversation
            backup_id: ID of the backup to delete
            user_id: ID of the user

        Returns:
            True if deletion was successful

        Raises:
            HTTPException: If deletion fails
        """
        try:
            # Verify backup exists and user has access
            backup_key = self.BACKUP_KEY_TEMPLATE.format(
                conversation_id=conversation_id,
                backup_id=backup_id
            )
            backup_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=backup_key
            )

            if not backup_data:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Backup not found"
                )

            if backup_data.get("user_id") != user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to this backup"
                )

            # Delete backup
            await self.dapr_client.delete_state(
                store_name="postgres-statestore",
                key=backup_key
            )

            # Update index
            await self._update_backup_index(conversation_id, None, user_id, remove_id=backup_id)

            logger.info(f"Backup {backup_id} deleted for conversation {conversation_id}")

            return True

        except HTTPException:
            raise
        except DaprInternalError as e:
            logger.error(f"Dapr error deleting backup: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to delete backup: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error deleting backup: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to delete backup"
            )

    async def _update_backup_index(
        self,
        conversation_id: str,
        backup_id: Optional[str],
        user_id: str,
        remove_id: Optional[str] = None
    ) -> None:
        """Update the backup index for a conversation.

        Args:
            conversation_id: ID of the conversation
            backup_id: ID of the new backup (if adding)
            user_id: ID of the user
            remove_id: ID of the backup to remove (if deleting)
        """
        index_key = self.BACKUP_INDEX_KEY_TEMPLATE.format(
            conversation_id=conversation_id
        )
        index_data = await self.dapr_client.get_state(
            store_name="postgres-statestore",
            key=index_key
        )

        if not index_data:
            # Create new index
            index_data = {
                "conversation_id": conversation_id,
                "user_id": user_id,
                "backups": [],
                "created_at": datetime.utcnow().isoformat(),
            }

        backups = index_data.get("backups", [])

        if backup_id:
            # Add new backup
            backups.append(backup_id)

            # Enforce max backups limit
            if len(backups) > self.MAX_BACKUPS_PER_CONVERSATION:
                # Remove oldest backup
                oldest_id = backups.pop(0)
                await self.delete_backup(
                    conversation_id=conversation_id,
                    backup_id=oldest_id,
                    user_id=user_id
                )

        if remove_id:
            # Remove backup from index
            backups = [b for b in backups if b != remove_id]

        index_data["backups"] = backups
        index_data["updated_at"] = datetime.utcnow().isoformat()

        # Save updated index
        await self.dapr_client.save_state(
            store_name="postgres-statestore",
            key=index_key,
            value=index_data
        )


# Global instance for dependency injection
state_backup_service = StateBackupService()
