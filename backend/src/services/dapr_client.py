"""Dapr Client Service for service invocation and component interaction."""

import json
import logging
from typing import Any, Dict, Optional, Union
from contextlib import contextmanager

from dapr.clients import DaprClient
from dapr.clients.exceptions import DaprInternalError
from fastapi import HTTPException, status

logger = logging.getLogger(__name__)


class DaprServiceClient:
    """Service for interacting with Dapr building blocks."""

    def __init__(self, dapr_client: Optional[DaprClient] = None):
        """Initialize the Dapr service client.

        Args:
            dapr_client: Optional Dapr client instance. If not provided, a new client will be created.
        """
        self._dapr_client = dapr_client

    @property
    def dapr_client(self) -> DaprClient:
        """Get or create Dapr client instance."""
        if self._dapr_client is None:
            # Create Dapr client with shorter timeout for better responsiveness
            self._dapr_client = DaprClient()
        return self._dapr_client

    @contextmanager
    def get_client(self):
        """Context manager for getting a Dapr client."""
        try:
            client = self.dapr_client
            yield client
        except Exception as e:
            logger.warning(f"Dapr client connection failed: {str(e)}. Dapr services may not be available.")
            # Don't yield a client if connection failed
            raise

    async def invoke_service(
        self,
        app_id: str,
        method: str,
        data: Optional[Union[Dict[str, Any], str]] = None,
        content_type: str = "application/json",
        metadata: Optional[Dict[str, str]] = None
    ) -> Any:
        """Invoke a method on another service via Dapr service invocation.

        Args:
            app_id: The ID of the target application
            method: The method name to invoke
            data: Optional data to send with the request
            content_type: Content type of the request
            metadata: Optional metadata for the request

        Returns:
            Response from the target service
        """
        try:
            with self.dapr_client as client:
                # Convert data to bytes if it's a dictionary
                if isinstance(data, dict):
                    data_bytes = json.dumps(data).encode('utf-8')
                elif isinstance(data, str):
                    data_bytes = data.encode('utf-8')
                else:
                    data_bytes = data if data else b''

                response = await client.invoke_method_async(
                    app_id=app_id,
                    method_name=method,
                    data=data_bytes,
                    content_type=content_type,
                    metadata=metadata
                )

                # Decode the response
                response_data = response.data.get_json()
                return response_data

        except DaprInternalError as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr service invocation failed due to connection issue (Dapr may not be ready): {str(e)}")
                # Return None to indicate that Dapr is not available, but don't raise an exception
                return None
            else:
                logger.error(f"Dapr service invocation failed: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Service invocation failed: {str(e)}"
                )
        except ConnectionError as e:
            logger.warning(f"Dapr service invocation connection failed (Dapr may not be ready): {str(e)}")
            return None
        except Exception as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr service invocation failed due to connection issue (Dapr may not be ready): {str(e)}")
                return None
            else:
                logger.error(f"Unexpected error during service invocation: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Service invocation error: {str(e)}"
                )

    async def save_state(
        self,
        store_name: str,
        key: str,
        value: Union[Dict[str, Any], str],
        etag: Optional[str] = None,
        options: Optional[Dict[str, Any]] = None
    ) -> bool:
        """Save state using Dapr state management.

        Args:
            store_name: Name of the state store component
            key: Key for the state
            value: Value to store
            etag: Optional ETag for concurrency control
            options: Optional state options

        Returns:
            True if state was saved successfully
        """
        try:
            with self.dapr_client as client:
                # Convert value to string if it's a dict
                if isinstance(value, dict):
                    value_str = json.dumps(value)
                else:
                    value_str = value

                await client.save_state_async(
                    store_name=store_name,
                    key=key,
                    value=value_str,
                    etag=etag,
                    options=options
                )

                logger.info(f"State saved successfully for key: {key}")
                return True

        except DaprInternalError as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr state save failed due to connection issue (Dapr may not be ready): {str(e)}")
                return False
            else:
                logger.error(f"Dapr state save failed: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"State save failed: {str(e)}"
                )
        except ConnectionError as e:
            logger.warning(f"Dapr state save connection failed (Dapr may not be ready): {str(e)}")
            return False
        except Exception as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr state save failed due to connection issue (Dapr may not be ready): {str(e)}")
                return False
            else:
                logger.error(f"Unexpected error during state save: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"State save error: {str(e)}"
                )

    async def get_state(
        self,
        store_name: str,
        key: str,
        consistency: Optional[str] = None
    ) -> Optional[Any]:
        """Get state using Dapr state management.

        Args:
            store_name: Name of the state store component
            key: Key for the state
            consistency: Optional consistency level

        Returns:
            Retrieved state value or None if not found
        """
        try:
            with self.dapr_client as client:
                response = await client.get_state_async(
                    store_name=store_name,
                    key=key,
                    consistency=consistency
                )

                if response.data:
                    # Try to parse as JSON, otherwise return as string
                    try:
                        return json.loads(response.data.decode('utf-8'))
                    except json.JSONDecodeError:
                        return response.data.decode('utf-8')
                else:
                    return None

        except DaprInternalError as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr state get failed due to connection issue (Dapr may not be ready): {str(e)}")
                return None
            else:
                logger.error(f"Dapr state get failed: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"State get failed: {str(e)}"
                )
        except ConnectionError as e:
            logger.warning(f"Dapr state get connection failed (Dapr may not be ready): {str(e)}")
            return None
        except Exception as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr state get failed due to connection issue (Dapr may not be ready): {str(e)}")
                return None
            else:
                logger.error(f"Unexpected error during state get: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"State get error: {str(e)}"
                )

    async def delete_state(
        self,
        store_name: str,
        key: str,
        etag: Optional[str] = None,
        options: Optional[Dict[str, Any]] = None
    ) -> bool:
        """Delete state using Dapr state management.

        Args:
            store_name: Name of the state store component
            key: Key for the state
            etag: Optional ETag for concurrency control
            options: Optional state options

        Returns:
            True if state was deleted successfully
        """
        try:
            with self.dapr_client as client:
                await client.delete_state_async(
                    store_name=store_name,
                    key=key,
                    etag=etag,
                    options=options
                )

                logger.info(f"State deleted successfully for key: {key}")
                return True

        except DaprInternalError as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr state delete failed due to connection issue (Dapr may not be ready): {str(e)}")
                return False
            else:
                logger.error(f"Dapr state delete failed: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"State delete failed: {str(e)}"
                )
        except ConnectionError as e:
            logger.warning(f"Dapr state delete connection failed (Dapr may not be ready): {str(e)}")
            return False
        except Exception as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr state delete failed due to connection issue (Dapr may not be ready): {str(e)}")
                return False
            else:
                logger.error(f"Unexpected error during state delete: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"State delete error: {str(e)}"
                )

    async def get_secret(
        self,
        store_name: str,
        key: str,
        metadata: Optional[Dict[str, str]] = None
    ) -> Optional[str]:
        """Retrieve a secret from Dapr secret store.

        Args:
            store_name: Name of the secret store component
            key: Key for the secret
            metadata: Optional metadata for the request

        Returns:
            Retrieved secret value or None if not found
        """
        try:
            with self.dapr_client as client:
                response = await client.get_secret_async(
                    store_name=store_name,
                    key=key,
                    metadata=metadata
                )

                # Return the secret value
                secrets = response.data
                return secrets.get(key)

        except DaprInternalError as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr secret get failed due to connection issue (Dapr may not be ready): {str(e)}")
                # Return None to indicate that Dapr is not available, but don't raise an exception
                return None
            else:
                logger.error(f"Dapr secret get failed: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Secret get failed: {str(e)}"
                )
        except ConnectionError as e:
            logger.warning(f"Dapr connection failed (Dapr may not be ready): {str(e)}")
            return None
        except Exception as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr secret get failed due to connection issue (Dapr may not be ready): {str(e)}")
                return None
            else:
                logger.error(f"Unexpected error during secret get: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Secret get error: {str(e)}"
                )

    async def publish_event(
        self,
        pubsub_name: str,
        topic_name: str,
        data: Union[Dict[str, Any], str],
        metadata: Optional[Dict[str, str]] = None
    ) -> bool:
        """Publish an event using Dapr pub/sub.

        Args:
            pubsub_name: Name of the pub/sub component
            topic_name: Name of the topic
            data: Data to publish
            metadata: Optional metadata for the event

        Returns:
            True if event was published successfully
        """
        try:
            with self.dapr_client as client:
                # Convert data to bytes if it's a dictionary
                if isinstance(data, dict):
                    data_bytes = json.dumps(data).encode('utf-8')
                elif isinstance(data, str):
                    data_bytes = data.encode('utf-8')
                else:
                    data_bytes = data if data else b''

                await client.publish_event_async(
                    pubsub_name=pubsub_name,
                    topic_name=topic_name,
                    data=data_bytes,
                    metadata=metadata
                )

                logger.info(f"Event published successfully to topic: {topic_name}")
                return True

        except DaprInternalError as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr event publish failed due to connection issue (Dapr may not be ready): {str(e)}")
                return False
            else:
                logger.error(f"Dapr event publish failed: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Event publish failed: {str(e)}"
                )
        except ConnectionError as e:
            logger.warning(f"Dapr event publish connection failed (Dapr may not be ready): {str(e)}")
            return False
        except Exception as e:
            # Check if this is a connection-related error
            error_msg = str(e).lower()
            if 'connection' in error_msg or 'refused' in error_msg or 'timeout' in error_msg or 'health' in error_msg:
                logger.warning(f"Dapr event publish failed due to connection issue (Dapr may not be ready): {str(e)}")
                return False
            else:
                logger.error(f"Unexpected error during event publish: {str(e)}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Event publish error: {str(e)}"
                )


# Global instance for dependency injection
dapr_service_client = DaprServiceClient()