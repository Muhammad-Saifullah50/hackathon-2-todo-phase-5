"""Secret Service for Dapr secrets management integration."""

import logging
from typing import Optional, Dict, Any
from datetime import datetime

from dapr.clients import DaprClient
from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class SecretService:
    """Service for managing secrets using Dapr secrets management."""

    def __init__(self, dapr_client=None):
        """Initialize the secret service.

        Args:
            dapr_client: Optional Dapr client instance. If not provided, the global instance will be used.
        """
        self.dapr_client = dapr_client or dapr_service_client

    async def get_secret(self, store_name: str, key: str) -> Optional[str]:
        """Retrieve a secret from Dapr secret store.

        Args:
            store_name: Name of the secret store component
            key: Key for the secret

        Returns:
            Retrieved secret value or None if not found
        """
        try:
            secret_value = await self.dapr_client.get_secret(
                store_name=store_name,
                key=key
            )

            if secret_value is not None:
                logger.info(f"Successfully retrieved secret with key: {key}")
            else:
                logger.debug(f"Secret with key {key} not found in store {store_name} or Dapr unavailable")

            return secret_value

        except HTTPException:
            # Re-raise HTTP exceptions
            raise
        except Exception as e:
            # Handle any other exceptions
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr connection issue when retrieving secret {key} from store {store_name}: {str(e)}")
                # Return None to indicate that Dapr is not available, but don't raise an exception
                return None
            else:
                logger.error(f"Error retrieving secret with key {key} from store {store_name}: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Failed to retrieve secret: {str(e)}"
                )

    async def get_multiple_secrets(self, store_name: str, keys: list[str]) -> Dict[str, str]:
        """Retrieve multiple secrets from Dapr secret store.

        Args:
            store_name: Name of the secret store component
            keys: List of keys for the secrets to retrieve

        Returns:
            Dictionary mapping keys to their secret values
        """
        secrets = {}
        for key in keys:
            try:
                secret_value = await self.get_secret(store_name, key)
                if secret_value is not None:
                    secrets[key] = secret_value
            except Exception as e:
                logger.error(f"Error retrieving secret {key}: {str(e)}")
                # Continue with other secrets even if one fails

        return secrets

    async def validate_secret_access(self, user_id: str, secret_key: str) -> bool:
        """Validate that a user has access to a specific secret.

        Args:
            user_id: ID of the user requesting access
            secret_key: Key of the secret to validate access for

        Returns:
            True if the user has access to the secret, False otherwise
        """
        try:
            # In a real implementation, this would check permissions
            # For now, we'll implement a basic validation based on naming convention
            # where secrets are prefixed with the user ID or role

            # Example: user secrets might be named as "user-{user_id}-{actual-secret-name}"
            if secret_key.startswith(f"user-{user_id}-"):
                return True

            # Or check if it's a shared service secret that all users can access
            shared_secrets_prefixes = ["db-", "redis-", "api-key-"]
            for prefix in shared_secrets_prefixes:
                if secret_key.startswith(prefix):
                    return True

            # For this basic implementation, we'll allow access to certain common secrets
            common_secrets = [
                "database-url", "redis-url", "jwt-secret",
                "api-key-default", "storage-connection-string"
            ]

            return secret_key in common_secrets

        except Exception as e:
            logger.error(f"Error validating secret access for user {user_id} and secret {secret_key}: {str(e)}")
            return False

    async def get_user_secret(self, user_id: str, secret_key: str) -> Optional[str]:
        """Retrieve a secret for a specific user with access validation.

        Args:
            user_id: ID of the user requesting the secret
            secret_key: Key of the secret to retrieve

        Returns:
            Retrieved secret value or None if not found or access denied
        """
        try:
            # Validate access first
            has_access = await self.validate_secret_access(user_id, secret_key)
            if not has_access:
                logger.warning(f"Access denied for user {user_id} to secret {secret_key}")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to this secret"
                )

            # Retrieve the secret
            secret_value = await self.get_secret("local-secret-store", secret_key)
            return secret_value

        except HTTPException:
            # Re-raise HTTP exceptions
            raise
        except Exception as e:
            logger.error(f"Error retrieving user secret for user {user_id} and key {secret_key}: {str(e)}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve secret: {str(e)}"
            )

    async def get_database_credentials(self) -> Dict[str, str]:
        """Retrieve database credentials from Dapr secret store.

        Returns:
            Dictionary containing database connection parameters
        """
        try:
            # Define the secrets needed for database connection
            db_secrets_keys = [
                "db-host", "db-port", "db-name", "db-username", "db-password",
                "database-url"  # Alternative: single connection string
            ]

            # Try to get database connection string first
            db_connection_string = await self.get_secret("local-secret-store", "database-url")
            if db_connection_string:
                return {"connection_string": db_connection_string}

            # Otherwise, get individual components
            db_secrets = await self.get_multiple_secrets("local-secret-store", db_secrets_keys)

            # Construct database URL from components
            if all(key in db_secrets for key in ["db-host", "db-username", "db-password", "db-name"]):
                host = db_secrets.get("db-host", "localhost")
                port = db_secrets.get("db-port", "5432")
                username = db_secrets["db-username"]
                password = db_secrets["db-password"]
                db_name = db_secrets["db-name"]

                connection_url = f"postgresql://{username}:{password}@{host}:{port}/{db_name}"
                return {
                    "connection_string": connection_url,
                    "host": host,
                    "port": port,
                    "username": username,
                    "database": db_name
                }

            logger.debug("Could not construct database connection from available secrets or Dapr unavailable")
            return {}

        except HTTPException:
            # Re-raise HTTP exceptions
            raise
        except Exception as e:
            # Handle connection-related errors gracefully
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr connection issue when retrieving database credentials: {str(e)}")
                # Return empty dict to indicate that Dapr is not available, but don't raise an exception
                return {}
            else:
                logger.error(f"Error retrieving database credentials: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Failed to retrieve database credentials: {str(e)}"
                )

    async def get_api_key(self, api_name: str) -> Optional[str]:
        """Retrieve an API key from Dapr secret store.

        Args:
            api_name: Name of the API for which to retrieve the key

        Returns:
            API key value or None if not found
        """
        try:
            # Try different possible key formats
            possible_keys = [
                f"{api_name}-api-key",
                f"api-key-{api_name}",
                f"{api_name}_api_key",
                api_name  # In case the api_name itself is the key
            ]

            for key in possible_keys:
                api_key = await self.get_secret("local-secret-store", key)
                if api_key:
                    logger.info(f"Retrieved API key for {api_name}")
                    return api_key

            logger.debug(f"No API key found for {api_name} or Dapr unavailable")
            return None

        except HTTPException:
            # Re-raise HTTP exceptions
            raise
        except Exception as e:
            # Handle connection-related errors gracefully
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr connection issue when retrieving API key for {api_name}: {str(e)}")
                # Return None to indicate that Dapr is not available, but don't raise an exception
                return None
            else:
                logger.error(f"Error retrieving API key for {api_name}: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Failed to retrieve API key: {str(e)}"
                )


# Global instance for dependency injection
secret_service = SecretService()