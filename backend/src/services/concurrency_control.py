"""ETag-based optimistic concurrency control for conversation state.

This module provides optimistic concurrency control using ETags,
preventing lost updates and ensuring data integrity in distributed scenarios.
"""

import hashlib
import json
import logging
from typing import Dict, Any, Optional
from datetime import datetime

from dapr.clients.exceptions import DaprInternalError
from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class ConcurrencyConflictError(Exception):
    """Exception raised when ETag indicates a conflict."""

    def __init__(self, message: str, current_etag: Optional[str] = None):
        self.message = message
        self.current_etag = current_etag
        super().__init__(message)


class ConcurrencyControlService:
    """Service for ETag-based optimistic concurrency control.

    ETags (Entity Tags) are used to implement optimistic locking:
    1. When reading state, capture the ETag
    2. When writing state, include the ETag
    3. Dapr validates the ETag; rejects if state changed
    4. On conflict, fetch latest state and retry

    This prevents lost updates in concurrent scenarios.
    """

    def __init__(self, dapr_client=None):
        """Initialize concurrency control service.

        Args:
            dapr_client: Optional Dapr client instance
        """
        self.dapr_client = dapr_client or dapr_service_client

    def generate_etag(self, data: Dict[str, Any]) -> str:
        """Generate an ETag from conversation data.

        ETags are hash values that change when data changes.
        Using SHA-256 for cryptographic strength and uniqueness.

        Args:
            data: Conversation data dictionary

        Returns:
            SHA-256 hash as hex string
        """
        # Create canonical JSON representation
        canonical = json.dumps(data, sort_keys=True, separators=(',', ':'))

        # Generate SHA-256 hash
        hash_value = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
        return hash_value

    async def save_with_etag(
        self,
        store_name: str,
        key: str,
        value: Dict[str, Any],
        expected_etag: Optional[str] = None,
        retry_on_conflict: bool = True,
        max_retries: int = 3
    ) -> tuple[bool, str]:
        """Save state with ETag validation.

        Args:
            store_name: Name of the state store
            key: State key
            value: Value to save
            expected_etag: Expected ETag for validation
            retry_on_conflict: Whether to retry on ETag conflicts
            max_retries: Maximum number of retry attempts

        Returns:
            Tuple of (success, new_etag)

        Raises:
            HTTPException: If save fails after all retries
        """
        retries = 0

        while retries < max_retries:
            try:
                # Generate new ETag for the value
                new_etag = self.generate_etag(value)

                # Save state with ETag
                await self.dapr_client.save_state(
                    store_name=store_name,
                    key=key,
                    value=value,
                    etag=expected_etag
                )

                logger.info(f"State saved successfully for key {key} with ETag {new_etag}")
                return True, new_etag

            except DaprInternalError as e:
                error_msg = str(e).lower()

                # Check if error is an ETag mismatch
                if "etag" in error_msg or "conflict" in error_msg or "precondition" in error_msg:
                    if not retry_on_conflict or retries >= max_retries - 1:
                        raise ConcurrencyConflictError(
                            f"State was modified by another operation. Please reload and try again."
                        )

                    # Get current state and retry
                    current_state = await self.dapr_client.get_state(
                        store_name=store_name,
                        key=key
                    )

                    if current_state:
                        # Merge or retry with current ETag
                        current_etag = self.generate_etag(current_state)
                        logger.warning(
                            f"ETag conflict for key {key}, retrying (attempt {retries + 1}/{max_retries})"
                        )
                        expected_etag = current_etag
                        retries += 1
                        continue
                    else:
                        raise ConcurrencyConflictError(
                            "State was deleted by another operation"
                        )

                # Other Dapr errors
                logger.error(f"Dapr error saving state: {e}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Failed to save state: {str(e)}"
                )

            except ConcurrencyConflictError:
                raise

            except Exception as e:
                logger.error(f"Unexpected error saving state: {e}", exc_info=True)
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Failed to save state: {str(e)}"
                )

        # Should not reach here
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Maximum retries exceeded for concurrent update"
        )

    async def get_with_etag(
        self,
        store_name: str,
        key: str
    ) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Get state with its ETag.

        Args:
            store_name: Name of the state store
            key: State key

        Returns:
            Tuple of (state_data, etag) or (None, None) if not found
        """
        try:
            state_data = await self.dapr_client.get_state(
                store_name=store_name,
                key=key
            )

            if state_data is None:
                return None, None

            # Generate ETag from retrieved data
            etag = self.generate_etag(state_data)

            return state_data, etag

        except DaprInternalError as e:
            logger.error(f"Dapr error getting state with ETag: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve state: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error getting state: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve state: {str(e)}"
            )

    async def delete_with_etag(
        self,
        store_name: str,
        key: str,
        expected_etag: str
    ) -> bool:
        """Delete state with ETag validation.

        Args:
            store_name: Name of the state store
            key: State key
            expected_etag: Expected ETag for validation

        Returns:
            True if deletion was successful

        Raises:
            ConcurrencyConflictError: If ETag mismatch
            HTTPException: If deletion fails
        """
        try:
            await self.dapr_client.delete_state(
                store_name=store_name,
                key=key,
                etag=expected_etag
            )

            logger.info(f"State deleted successfully for key {key} with ETag validation")
            return True

        except DaprInternalError as e:
            error_msg = str(e).lower()

            # Check if error is an ETag mismatch
            if "etag" in error_msg or "conflict" in error_msg or "precondition" in error_msg:
                raise ConcurrencyConflictError(
                    "State was modified by another operation. Cannot delete."
                )

            logger.error(f"Dapr error deleting state: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to delete state: {str(e)}"
            )

        except ConcurrencyConflictError:
            raise

        except Exception as e:
            logger.error(f"Unexpected error deleting state: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to delete state: {str(e)}"
            )

    async def compare_and_update(
        self,
        store_name: str,
        key: str,
        update_fn: callable[[Dict[str, Any]], Dict[str, Any]]
    ) -> tuple[bool, str]:
        """Compare current state, apply update function, and save.

        This provides atomic update semantics with automatic retries.

        Args:
            store_name: Name of the state store
            key: State key
            update_fn: Function that takes current state and returns updated state

        Returns:
            Tuple of (success, new_etag)

        Raises:
            HTTPException: If update fails after all retries
        """
        retries = 0
        max_retries = 3

        while retries < max_retries:
            # Get current state with ETag
            current_state, current_etag = await self.get_with_etag(
                store_name=store_name,
                key=key
            )

            if current_state is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="State not found"
                )

            # Apply update function
            updated_state = update_fn(current_state)

            # Try to save with ETag
            try:
                success, new_etag = await self.save_with_etag(
                    store_name=store_name,
                    key=key,
                    value=updated_state,
                    expected_etag=current_etag,
                    retry_on_conflict=False  # We handle retrying here
                )
                return success, new_etag

            except ConcurrencyConflictError:
                # Retry with latest state
                retries += 1
                logger.warning(
                    f"Compare-and-update conflict for key {key}, retrying (attempt {retries}/{max_retries})"
                )
                continue

        # Should not reach here
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Maximum retries exceeded for concurrent update"
        )


# Global instance for dependency injection
concurrency_control_service = ConcurrencyControlService()
