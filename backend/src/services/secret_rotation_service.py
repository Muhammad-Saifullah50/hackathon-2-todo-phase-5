"""Secret rotation mechanisms using Dapr secrets.

This module provides automated secret rotation for enhanced security,
including rotation scheduling, version management, and notification.
"""

import logging
from typing import Dict, Any, List, Optional
from datetime import datetime, timedelta

from dapr.clients.exceptions import DaprInternalError
from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class SecretRotationService:
    """Service for rotating secrets using Dapr secrets management.

    This service provides:
    - Automatic rotation based on age
    - Manual rotation triggering
    - Version history tracking
    - Rotation event notifications

    Rotation Configuration:
    - Default rotation interval: 90 days
    - Maximum versions to retain: 3
    - Notification on rotation completion
    """

    # Configuration
    DEFAULT_ROTATION_DAYS = 90
    MAX_VERSIONS_RETAIN = 3
    ROTATION_STATE_KEY = "secret-rotation-state"

    def __init__(self, dapr_client=None):
        """Initialize secret rotation service.

        Args:
            dapr_client: Optional Dapr client instance
        """
        self.dapr_client = dapr_client or dapr_service_client

    async def schedule_rotation(
        self,
        secret_key: str,
        rotation_days: int = DEFAULT_ROTATION_DAYS,
        schedule_notification: Optional[Dict[str, Any]] = None
    ) -> str:
        """Schedule a secret for automatic rotation.

        Args:
            secret_key: Key of the secret to schedule
            rotation_days: Number of days until rotation
            schedule_notification: Optional notification configuration

        Returns:
            Scheduled rotation ID

        Raises:
            HTTPException: If scheduling fails
        """
        try:
            # Get rotation state
            rotation_state = await self._get_rotation_state()

            # Calculate rotation date
            rotation_date = datetime.utcnow() + timedelta(days=rotation_days)

            # Add to schedule
            rotation_id = f"rotation-{secret_key}-{int(datetime.utcnow().timestamp())}"
            rotation_schedules = rotation_state.get("schedules", {})
            rotation_schedules[rotation_id] = {
                "secret_key": secret_key,
                "scheduled_for": rotation_date.isoformat(),
                "rotation_days": rotation_days,
                "status": "scheduled",
                "created_at": datetime.utcnow().isoformat(),
                "notification": schedule_notification,
            }

            rotation_state["schedules"] = rotation_schedules
            rotation_state["updated_at"] = datetime.utcnow().isoformat()

            # Save updated state
            await self.dapr_client.save_state(
                store_name="local-secret-store",
                key=self.ROTATION_STATE_KEY,
                value=rotation_state
            )

            logger.info(
                f"Secret {secret_key} scheduled for rotation on {rotation_date}"
            )
            return rotation_id

        except DaprInternalError as e:
            logger.error(f"Dapr error scheduling rotation: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to schedule rotation: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error scheduling rotation: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to schedule rotation: {str(e)}"
            )

    async def rotate_secret(
        self,
        secret_key: str,
        new_value: str,
        preserve_old: bool = True,
        reason: Optional[str] = None
    ) -> Dict[str, Any]:
        """Rotate a secret with a new value.

        Args:
            secret_key: Key of the secret to rotate
            new_value: New value for the secret
            preserve_old: Whether to keep old versions
            reason: Optional reason for the rotation

        Returns:
            Rotation result with old and new version info

        Raises:
            HTTPException: If rotation fails
        """
        try:
            # Get current secret value
            current_value = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=secret_key
            )

            if current_value is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Secret not found"
                )

            # Get rotation history for this secret
            rotation_history = await self._get_rotation_history(secret_key)

            # Archive old value if preserving
            old_version_id = None
            if preserve_old and current_value:
                old_version_id = f"{secret_key}-v{len(rotation_history) + 1}"
                await self.dapr_client.save_state(
                    store_name="local-secret-store",
                    key=old_version_id,
                    value={
                        "original_key": secret_key,
                        "value": current_value,
                        "archived_at": datetime.utcnow().isoformat(),
                        "rotation_reason": reason,
                    }
                )
                rotation_history.append(old_version_id)

                # Enforce maximum versions retention
                if len(rotation_history) > self.MAX_VERSIONS_RETAIN:
                    # Remove oldest version
                    oldest_version = rotation_history.pop(0)
                    await self.dapr_client.delete_state(
                        store_name="local-secret-store",
                        key=oldest_version
                    )
                    logger.info(f"Removed old secret version: {oldest_version}")

            # Create new version
            new_version_id = f"{secret_key}-v{len(rotation_history) + 1}"

            # Save new value
            await self.dapr_client.save_state(
                store_name="local-secret-store",
                key=new_version_id,
                value={
                    "original_key": secret_key,
                    "value": new_value,
                    "created_at": datetime.utcnow().isoformat(),
                    "rotation_reason": reason,
                    "is_active": True,
                }
            )

            # Update rotation history
            rotation_history_key = f"{secret_key}-rotation-history"
            await self.dapr_client.save_state(
                store_name="local-secret-store",
                key=rotation_history_key,
                value={
                    "secret_key": secret_key,
                    "versions": rotation_history,
                    "current_version": new_version_id,
                    "last_rotated_at": datetime.utcnow().isoformat(),
                }
            )

            # Remove from rotation schedule if exists
            await self._remove_from_schedule(secret_key)

            logger.info(f"Secret {secret_key} rotated successfully")
            return {
                "secret_key": secret_key,
                "old_value": current_value if not preserve_old else None,
                "new_value": new_value,
                "new_version_id": new_version_id,
                "rotation_reason": reason,
            }

        except HTTPException:
            raise
        except DaprInternalError as e:
            logger.error(f"Dapr error rotating secret: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to rotate secret: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error rotating secret: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to rotate secret: {str(e)}"
            )

    async def get_rotation_history(self, secret_key: str) -> List[Dict[str, Any]]:
        """Get rotation history for a secret.

        Args:
            secret_key: Key of the secret

        Returns:
            List of version IDs in rotation history
        """
        try:
            rotation_history_key = f"{secret_key}-rotation-history"
            history_data = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=rotation_history_key
            )

            if history_data:
                return history_data.get("versions", [])
            return []

        except Exception as e:
            logger.error(f"Error getting rotation history: {e}")
            return []

    async def check_due_rotations(self) -> List[Dict[str, Any]]:
        """Check for secrets that are due for rotation.

        Returns:
            List of secrets that should be rotated

        Raises:
            HTTPException: If check fails
        """
        try:
            # Get rotation state
            rotation_state = await self._get_rotation_state()
            schedules = rotation_state.get("schedules", {})
            now = datetime.utcnow()

            due_rotations = []

            for rotation_id, schedule in schedules.items():
                if schedule.get("status") != "scheduled":
                    continue

                scheduled_for = datetime.fromisoformat(schedule["scheduled_for"])

                if scheduled_for <= now:
                    due_rotations.append({
                        "rotation_id": rotation_id,
                        "secret_key": schedule["secret_key"],
                        "scheduled_for": schedule["scheduled_for"],
                        "overdue_days": (now - scheduled_for).days,
                    })

            return due_rotations

        except Exception as e:
            logger.error(f"Error checking due rotations: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to check due rotations: {str(e)}"
            )

    async def _get_rotation_state(self) -> Dict[str, Any]:
        """Get rotation state from Dapr store."""
        try:
            state = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=self.ROTATION_STATE_KEY
            )
            return state or {"schedules": {}, "updated_at": datetime.utcnow().isoformat()}
        except Exception:
            return {"schedules": {}, "updated_at": datetime.utcnow().isoformat()}

    async def _get_rotation_history(self, secret_key: str) -> List[str]:
        """Get rotation history for a specific secret."""
        try:
            rotation_history_key = f"{secret_key}-rotation-history"
            history_data = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=rotation_history_key
            )
            return history_data.get("versions", []) if history_data else []
        except Exception:
            return []

    async def _remove_from_schedule(self, secret_key: str) -> None:
        """Remove a secret from rotation schedule."""
        try:
            rotation_state = await self._get_rotation_state()
            schedules = rotation_state.get("schedules", {})

            # Find and remove matching schedules
            to_remove = [
                rid for rid, s in schedules.items()
                if s.get("secret_key") == secret_key and s.get("status") == "scheduled"
            ]

            for rid in to_remove:
                del schedules[rid]

            rotation_state["schedules"] = schedules
            rotation_state["updated_at"] = datetime.utcnow().isoformat()

            await self.dapr_client.save_state(
                store_name="local-secret-store",
                key=self.ROTATION_STATE_KEY,
                value=rotation_state
            )
        except Exception as e:
            logger.error(f"Error removing from rotation schedule: {e}")


# Global instance for dependency injection
secret_rotation_service = SecretRotationService()
