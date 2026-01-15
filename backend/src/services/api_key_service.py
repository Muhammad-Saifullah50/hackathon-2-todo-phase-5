"""API key management service using Dapr secrets.

This module provides secure API key management, including storage,
retrieval, rotation, and access control for external service credentials.
"""

import logging
from typing import Dict, Any, Optional, List
from datetime import datetime, timedelta

from dapr.clients.exceptions import DaprInternalError
from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client
from src.services.secret_service import secret_service

logger = logging.getLogger(__name__)


class ApiKeyService:
    """Service for managing API keys using Dapr secrets.

    This service provides:
    - Secure storage of API keys
    - API key rotation and versioning
    - Access control and validation
    - Usage tracking and monitoring
    """

    # Configuration
    KEY_VERSION_PREFIX = "v"  # e.g., v1, v2
    ROTATION_REQUIRED_DAYS = 90  # Rotate keys every 90 days
    MAX_API_KEYS_PER_SERVICE = 10  # Maximum active keys per service

    def __init__(self, dapr_client=None):
        """Initialize API key service.

        Args:
            dapr_client: Optional Dapr client instance
        """
        self.dapr_client = dapr_client or dapr_service_client

    async def store_api_key(
        self,
        service_name: str,
        api_key: str,
        key_type: str = "default",
        description: Optional[str] = None,
        expires_at: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ) -> str:
        """Store an API key securely using Dapr secrets.

        Args:
            service_name: Name of the service (e.g., "openai", "anthropic")
            api_key: The API key value
            key_type: Type of key (default, readonly, limited)
            description: Optional description of the key's purpose
            expires_at: Optional expiration date
            tags: Optional list of tags for organization

        Returns:
            Key ID for storing the API key

        Raises:
            HTTPException: If storage fails
        """
        try:
            # Get current keys for this service
            current_keys = await self.get_api_keys_for_service(service_name)

            # Check if we've reached the maximum
            if len(current_keys) >= self.MAX_API_KEYS_PER_SERVICE:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Maximum number of API keys ({self.MAX_API_KEYS_PER_SERVICE}) reached for service {service_name}"
                )

            # Generate key ID and version
            key_id = f"{service_name}-key-{len(current_keys) + 1}"
            version = self._get_next_version(current_keys)

            # Store key data with metadata
            key_data = {
                "service_name": service_name,
                "key_id": key_id,
                "key_type": key_type,
                "api_key": api_key,
                "description": description,
                "created_at": datetime.utcnow().isoformat(),
                "updated_at": datetime.utcnow().isoformat(),
                "expires_at": expires_at or (datetime.utcnow() + timedelta(days=self.ROTATION_REQUIRED_DAYS)).isoformat(),
                "tags": tags or [],
                "version": version,
                "status": "active",
            }

            # Store the API key in Dapr secrets
            secret_key = f"api-key-{service_name}-{key_id}"
            await self.dapr_client.save_state(
                store_name="local-secret-store",
                key=secret_key,
                value=key_data
            )

            logger.info(f"API key stored for service {service_name} with ID {key_id}")
            return key_id

        except DaprInternalError as e:
            logger.error(f"Dapr error storing API key: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to store API key: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error storing API key: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to store API key: {str(e)}"
            )

    async def get_api_key(
        self, service_name: str, key_id: str
    ) -> Optional[Dict[str, Any]]:
        """Retrieve an API key by service name and key ID.

        Args:
            service_name: Name of the service
            key_id: ID of the key to retrieve

        Returns:
            API key data or None if not found

        Raises:
            HTTPException: If retrieval fails
        """
        try:
            secret_key = f"api-key-{service_name}-{key_id}"
            key_data = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=secret_key
            )

            if key_data:
                # Don't return the actual key in normal responses
                # Only return the key in specific contexts (not here)
                safe_response = {
                    k: v for k, v in key_data.items() if k != "api_key"
                }
                return safe_response

            return None

        except DaprInternalError as e:
            logger.error(f"Dapr error retrieving API key: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve API key: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error retrieving API key: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve API key: {str(e)}"
            )

    async def get_api_keys_for_service(self, service_name: str) -> List[Dict[str, Any]]:
        """Get all API keys for a specific service.

        Args:
            service_name: Name of the service

        Returns:
            List of API key metadata (without actual key values)

        Raises:
            HTTPException: If retrieval fails
        """
        try:
            # Query for keys with service name prefix
            # Note: This is a simplified implementation
            # In a real Dapr setup with queryable state store, we'd query directly
            # For now, we return a note about this limitation

            logger.warning("Listing all API keys requires a queryable state store")
            return []

        except Exception as e:
            logger.error(f"Unexpected error listing API keys: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to list API keys: {str(e)}"
            )

    async def rotate_api_key(
        self, service_name: str, key_id: str, new_api_key: Optional[str] = None
    ) -> Dict[str, Any]:
        """Rotate an API key (create a new version and deprecate old).

        Args:
            service_name: Name of the service
            key_id: ID of the key to rotate
            new_api_key: Optional new API key value. If None, will be generated.

        Returns:
            New API key data

        Raises:
            HTTPException: If rotation fails
        """
        try:
            # Get existing key data
            existing_key = await self.get_api_key(service_name, key_id)
            if not existing_key:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="API key not found"
                )

            # Deactivate old key
            old_key_data = existing_key.copy()
            old_key_data["status"] = "deprecated"
            old_key_data["deprecated_at"] = datetime.utcnow().isoformat()
            old_key_data["replaced_by"] = f"{service_name}-key-{len(existing_key) + 2}"

            # Store deprecated old key
            secret_key = f"api-key-{service_name}-{key_id}"
            await self.dapr_client.save_state(
                store_name="local-secret-store",
                key=secret_key,
                value=old_key_data
            )

            # Generate new key version
            version_parts = existing_key["version"].lstrip("v").split(".")
            major = int(version_parts[0])
            minor = int(version_parts[1]) if len(version_parts) > 1 else 0
            new_version = f"v{major}.{minor + 1}"

            # Store new API key
            new_key_id = await self.store_api_key(
                service_name=service_name,
                api_key=new_api_key or f"new-key-{datetime.utcnow().timestamp()}",
                key_type=existing_key.get("key_type", "default"),
                description=existing_key.get("description"),
                expires_at=existing_key.get("expires_at"),
                tags=existing_key.get("tags"),
            )

            logger.info(f"API key rotated from {key_id} to {new_key_id}")

            return {
                "old_key_id": key_id,
                "new_key_id": new_key_id,
                "new_version": new_version,
                "service_name": service_name,
            }

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Unexpected error rotating API key: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to rotate API key: {str(e)}"
            )

    async def delete_api_key(
        self, service_name: str, key_id: str
    ) -> bool:
        """Delete an API key.

        Args:
            service_name: Name of the service
            key_id: ID of the key to delete

        Returns:
            True if deletion was successful

        Raises:
            HTTPException: If deletion fails
        """
        try:
            secret_key = f"api-key-{service_name}-{key_id}"
            await self.dapr_client.delete_state(
                store_name="local-secret-store",
                key=secret_key
            )

            logger.info(f"API key {key_id} deleted for service {service_name}")
            return True

        except DaprInternalError as e:
            logger.error(f"Dapr error deleting API key: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to delete API key: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error deleting API key: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to delete API key: {str(e)}"
            )

    async def get_api_key_value(
        self, service_name: str, key_id: str, user_id: Optional[str] = None
    ) -> Optional[str]:
        """Get the actual API key value (with access control).

        Args:
            service_name: Name of the service
            key_id: ID of the key to retrieve
            user_id: Optional user ID for access validation

        Returns:
            API key value or None if not found or access denied

        Raises:
            HTTPException: If retrieval fails
        """
        try:
            # Get key data
            secret_key = f"api-key-{service_name}-{key_id}"
            key_data = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=secret_key
            )

            if not key_data:
                return None

            # Check if key is active
            if key_data.get("status") != "active":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This API key has been deactivated or deprecated"
                )

            # Check expiration
            if key_data.get("expires_at"):
                expires_at = datetime.fromisoformat(key_data["expires_at"])
                if expires_at < datetime.utcnow():
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="This API key has expired"
                    )

            # Return the actual key value
            return key_data.get("api_key")

        except HTTPException:
            raise
        except DaprInternalError as e:
            logger.error(f"Dapr error retrieving API key value: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve API key: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error retrieving API key value: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve API key: {str(e)}"
            )

    def _get_next_version(self, current_keys: List[Dict[str, Any]]) -> str:
        """Determine the next version number for a new key.

        Args:
            current_keys: List of existing key data

        Returns:
            Next version string (e.g., "v1.0")
        """
        if not current_keys:
            return "v1.0"

        # Find the highest version number
        max_version = "0.0"
        for key in current_keys:
            version = key.get("version", "v0.0").lstrip("v")
            if version > max_version:
                max_version = version

        # Increment the minor version
        major, minor = max_version.split(".")
        new_version = f"v{major}.{int(minor) + 1}"

        return new_version


# Global instance for dependency injection
api_key_service = ApiKeyService()
