"""Access control for secrets using Dapr authorization.

This module provides fine-grained access control for secret management,
including role-based permissions, user-based access, and audit logging.
"""

import logging
from typing import Dict, Any, List, Optional, Set
from datetime import datetime
from enum import Enum

from dapr.clients.exceptions import DaprInternalError
from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class Permission(Enum):
    """Permission levels for secret access."""

    READ = "read"
    WRITE = "write"
    DELETE = "delete"
    ROTATE = "rotate"
    ADMIN = "admin"


class Role(Enum):
    """User roles for secret access."""

    ADMIN = "admin"
    SERVICE = "service"
    USER = "user"


class SecretAccessControlService:
    """Service for controlling access to secrets using Dapr authorization.

    This service provides:
    - Role-based access control (RBAC)
    - User-specific secret access
    - Service-to-service secret sharing
    - Permission validation
    - Access logging for auditing
    """

    # Configuration
    ACCESS_LOG_KEY = "secret-access-log"
    ROLE_PERMISSIONS = {
        Role.ADMIN: {Permission.READ, Permission.WRITE, Permission.DELETE, Permission.ROTATE, Permission.ADMIN},
        Role.SERVICE: {Permission.READ, Permission.WRITE},
        Role.USER: {Permission.READ},
    }

    def __init__(self, dapr_client=None):
        """Initialize secret access control service.

        Args:
            dapr_client: Optional Dapr client instance
        """
        self.dapr_client = dapr_client or dapr_service_client

    async def check_permission(
        self,
        secret_key: str,
        user_id: str,
        required_permission: Permission,
        user_role: Role = Role.USER
    ) -> bool:
        """Check if a user has permission to access a secret.

        Args:
            secret_key: Key of the secret to access
            user_id: ID of the user requesting access
            required_permission: Permission level required
            user_role: Role of the user

        Returns:
            True if user has permission, False otherwise
        """
        try:
            # Get user's assigned role
            assigned_role = await self._get_user_role(user_id)
            if not assigned_role:
                logger.warning(f"No role assigned to user {user_id}")
                return False

            # Check if role has required permission
            role_permissions = self.ROLE_PERMISSIONS.get(assigned_role, set())
            if required_permission not in role_permissions:
                logger.warning(
                    f"User {user_id} (role: {assigned_role}) lacks "
                    f"permission {required_permission.value} for secret {secret_key}"
                )
                return False

            # Check if user has specific access to this secret
            user_secrets = await self._get_user_secrets(user_id)
            if secret_key not in user_secrets:
                # Check if it's a shared secret (service-level)
                if not await self._is_shared_secret(secret_key):
                    logger.warning(
                        f"User {user_id} has no access to secret {secret_key}"
                    )
                    return False

            return True

        except Exception as e:
            logger.error(f"Error checking permission: {e}")
            return False

    async def grant_access(
        self,
        secret_key: str,
        user_id: str,
        permissions: List[Permission],
        granted_by: str,
        expires_at: Optional[str] = None,
    ) -> bool:
        """Grant access to a secret for a user.

        Args:
            secret_key: Key of the secret
            user_id: ID of the user to grant access
            permissions: List of permissions to grant
            granted_by: ID of the user granting access
            expires_at: Optional expiration date

        Returns:
            True if access was granted

        Raises:
            HTTPException: If grant fails
        """
        try:
            # Get current user-secrets mapping
            user_secrets_key = f"user-secrets-{user_id}"
            current_mapping = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=user_secrets_key
            )

            if not current_mapping:
                current_mapping = {"secrets": {}, "updated_at": datetime.utcnow().isoformat()}

            # Add secret with permissions
            secret_entry = {
                "secret_key": secret_key,
                "permissions": [p.value for p in permissions],
                "granted_at": datetime.utcnow().isoformat(),
                "granted_by": granted_by,
                "expires_at": expires_at,
            }

            current_mapping["secrets"][secret_key] = secret_entry
            current_mapping["updated_at"] = datetime.utcnow().isoformat()

            # Save updated mapping
            await self.dapr_client.save_state(
                store_name="local-secret-store",
                key=user_secrets_key,
                value=current_mapping
            )

            # Log the grant
            await self._log_access(
                action="grant_access",
                secret_key=secret_key,
                user_id=user_id,
                granted_by=granted_by,
                permissions=permissions,
            )

            logger.info(f"Access granted to secret {secret_key} for user {user_id}")
            return True

        except DaprInternalError as e:
            logger.error(f"Dapr error granting access: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to grant access: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error granting access: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to grant access: {str(e)}"
            )

    async def revoke_access(
        self,
        secret_key: str,
        user_id: str,
        revoked_by: str
    ) -> bool:
        """Revoke access to a secret for a user.

        Args:
            secret_key: Key of the secret
            user_id: ID of the user to revoke access
            revoked_by: ID of the user revoking access

        Returns:
            True if access was revoked

        Raises:
            HTTPException: If revoke fails
        """
        try:
            # Get current user-secrets mapping
            user_secrets_key = f"user-secrets-{user_id}"
            current_mapping = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=user_secrets_key
            )

            if not current_mapping or secret_key not in current_mapping.get("secrets", {}):
                logger.warning(f"No existing access to revoke for secret {secret_key}")
                return False

            # Remove secret from mapping
            del current_mapping["secrets"][secret_key]
            current_mapping["updated_at"] = datetime.utcnow().isoformat()

            # Save updated mapping
            await self.dapr_client.save_state(
                store_name="local-secret-store",
                key=user_secrets_key,
                value=current_mapping
            )

            # Log the revoke
            await self._log_access(
                action="revoke_access",
                secret_key=secret_key,
                user_id=user_id,
                revoked_by=revoked_by,
            )

            logger.info(f"Access revoked for secret {secret_key} from user {user_id}")
            return True

        except DaprInternalError as e:
            logger.error(f"Dapr error revoking access: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to revoke access: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error revoking access: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to revoke access: {str(e)}"
            )

    async def get_access_log(
        self,
        secret_key: Optional[str] = None,
        user_id: Optional[str] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """Get access log entries.

        Args:
            secret_key: Optional filter by specific secret
            user_id: Optional filter by specific user
            limit: Maximum number of entries to return

        Returns:
            List of access log entries

        Raises:
            HTTPException: If retrieval fails
        """
        try:
            log_data = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=self.ACCESS_LOG_KEY
            )

            if not log_data:
                return []

            entries = log_data.get("entries", [])

            # Apply filters
            filtered = entries

            if secret_key:
                filtered = [e for e in filtered if e.get("secret_key") == secret_key]

            if user_id:
                filtered = [e for e in filtered if e.get("user_id") == user_id]

            # Sort by timestamp (newest first) and limit
            filtered.sort(key=lambda e: e.get("timestamp", ""), reverse=True)

            return filtered[:limit]

        except DaprInternalError as e:
            logger.error(f"Dapr error getting access log: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to get access log: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error getting access log: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to get access log: {str(e)}"
            )

    async def _get_user_role(self, user_id: str) -> Optional[Role]:
        """Get the role assigned to a user."""
        try:
            role_key = f"user-role-{user_id}"
            role_data = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=role_key
            )

            if role_data:
                role_str = role_data.get("role", Role.USER.value)
                try:
                    return Role(role_str)
                except ValueError:
                    return Role.USER

            return Role.USER

        except Exception as e:
            logger.error(f"Error getting user role: {e}")
            return Role.USER

    async def _get_user_secrets(self, user_id: str) -> List[str]:
        """Get list of secrets a user has access to."""
        try:
            user_secrets_key = f"user-secrets-{user_id}"
            mapping = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=user_secrets_key
            )

            if mapping:
                return list(mapping.get("secrets", {}).keys())

            return []

        except Exception as e:
            logger.error(f"Error getting user secrets: {e}")
            return []

    async def _is_shared_secret(self, secret_key: str) -> bool:
        """Check if a secret is shared (service-level)."""
        # Secrets starting with "service-" or "shared-" are shared
        return secret_key.startswith(("service-", "shared-"))

    async def _log_access(
        self,
        action: str,
        secret_key: str,
        user_id: Optional[str] = None,
        granted_by: Optional[str] = None,
        revoked_by: Optional[str] = None,
        permissions: Optional[List[Permission]] = None,
    ) -> None:
        """Log an access control event.

        Args:
            action: Type of action (grant_access, revoke_access, check_permission)
            secret_key: Key of the secret involved
            user_id: User ID involved
            granted_by: ID of user granting access
            revoked_by: ID of user revoking access
            permissions: List of permissions involved
        """
        try:
            # Get current log
            log_data = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=self.ACCESS_LOG_KEY
            )

            if not log_data:
                log_data = {"entries": [], "created_at": datetime.utcnow().isoformat()}

            # Add new entry
            entry = {
                "timestamp": datetime.utcnow().isoformat(),
                "action": action,
                "secret_key": secret_key,
                "user_id": user_id,
                "granted_by": granted_by,
                "revoked_by": revoked_by,
                "permissions": [p.value for p in permissions] if permissions else [],
            }

            log_data["entries"].append(entry)

            # Keep only last 1000 entries
            if len(log_data["entries"]) > 1000:
                log_data["entries"] = log_data["entries"][-1000:]

            # Save log
            await self.dapr_client.save_state(
                store_name="local-secret-store",
                key=self.ACCESS_LOG_KEY,
                value=log_data
            )

        except Exception as e:
            logger.error(f"Error logging access: {e}")


# Global instance for dependency injection
secret_access_control_service = SecretAccessControlService()
