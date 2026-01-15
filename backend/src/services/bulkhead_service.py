"""Bulkhead isolation patterns for service calls.

This module provides bulkhead isolation to prevent cascading failures
by partitioning resources and limiting the impact of failures to specific groups.
"""

import asyncio
import logging
from typing import Any, Callable, Dict, Optional, List, TypeVar
from datetime import datetime, timedelta
from enum import Enum
from dataclasses import dataclass
from asyncio import Semaphore
import time

from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)

T = TypeVar('T')


class BulkheadType(Enum):
    """Types of bulkheads available."""

    THREAD_POOL = "thread_pool"
    CONNECTION_POOL = "connection_pool"
    RESOURCE_POOL = "resource_pool"
    SERVICE_GROUP = "service_group"


@dataclass
class BulkheadConfig:
    """Configuration for bulkhead isolation."""

    max_concurrent: int = 10
    queue_size: int = 100
    timeout: float = 30.0
    circuit_breaker_enabled: bool = True
    failure_threshold: int = 5
    reset_timeout: float = 60.0


@dataclass
class BulkheadMetrics:
    """Metrics for monitoring bulkhead performance."""

    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    rejected_requests: int = 0
    current_concurrent: int = 0
    max_concurrent_reached: int = 0
    avg_response_time: float = 0.0
    last_updated: Optional[datetime] = None


class BulkheadState(Enum):
    """States of a bulkhead."""

    CLOSED = "closed"  # Normal operation
    OPEN = "open"      # Bulkhead full, rejecting requests
    HALF_OPEN = "half_open"  # Testing state


class Bulkhead:
    """A single bulkhead with resource isolation."""

    def __init__(self, name: str, config: BulkheadConfig):
        self.name = name
        self.config = config
        self.semaphore = asyncio.Semaphore(config.max_concurrent)
        self.queue_semaphore = asyncio.Semaphore(config.queue_size)
        self.metrics = BulkheadMetrics()
        self._circuit_state = BulkheadState.CLOSED
        self._circuit_failure_count = 0
        self._circuit_last_failure: Optional[datetime] = None
        self._response_times: List[float] = []
        self._lock = asyncio.Lock()

    async def execute(self, operation: Callable, *args, **kwargs) -> T:
        """Execute an operation within the bulkhead.

        Args:
            operation: The operation to execute
            *args: Arguments for the operation
            **kwargs: Keyword arguments for the operation

        Returns:
            The result of the operation

        Raises:
            HTTPException: If bulkhead is full or circuit is open
        """
        async with self._lock:
            self.metrics.total_requests += 1
            self.metrics.last_updated = datetime.utcnow()

        # Check circuit breaker
        if self._is_circuit_open():
            async with self._lock:
                self.metrics.rejected_requests += 1
            logger.warning(f"Bulkhead {self.name} circuit is open, rejecting request")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Bulkhead {self.name} is temporarily unavailable due to circuit breaker"
            )

        # Try to acquire queue slot
        try:
            await asyncio.wait_for(self.queue_semaphore.acquire(), timeout=0.1)
        except asyncio.TimeoutError:
            async with self._lock:
                self.metrics.rejected_requests += 1
            logger.warning(f"Bulkhead {self.name} queue is full, rejecting request")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Bulkhead {self.name} queue is full"
            )

        try:
            # Try to acquire execution slot
            await asyncio.wait_for(self.semaphore.acquire(), timeout=self.config.timeout)

            try:
                # Track concurrent executions
                async with self._lock:
                    self.metrics.current_concurrent += 1
                    if self.metrics.current_concurrent > self.config.max_concurrent:
                        self.metrics.max_concurrent_reached += 1

                # Execute the operation
                start_time = time.time()
                result = await operation(*args, **kwargs)
                response_time = time.time() - start_time

                # Record success
                await self._record_success(response_time)

                return result

            finally:
                # Release execution slot
                self.semaphore.release()
                async with self._lock:
                    self.metrics.current_concurrent -= 1

        except asyncio.TimeoutError:
            # Operation timed out waiting for execution slot
            await self._record_failure("timeout")
            raise HTTPException(
                status_code=status.HTTP_408_REQUEST_TIMEOUT,
                detail=f"Bulkhead {self.name} operation timed out waiting for execution slot"
            )

        except Exception as e:
            # Operation failed
            await self._record_failure(str(e))
            raise

        finally:
            # Release queue slot
            self.queue_semaphore.release()

    async def _record_success(self, response_time: float):
        """Record a successful operation."""
        async with self._lock:
            self.metrics.successful_requests += 1
            self._circuit_failure_count = 0  # Reset failure count on success

            # Update response time metrics
            self._response_times.append(response_time)
            if len(self._response_times) > 100:  # Keep last 100 measurements
                self._response_times = self._response_times[-100:]

            # Calculate average response time
            if self._response_times:
                self.metrics.avg_response_time = sum(self._response_times) / len(self._response_times)

    async def _record_failure(self, error_message: str):
        """Record a failed operation."""
        async with self._lock:
            self.metrics.failed_requests += 1

            # Update circuit breaker
            if self.config.circuit_breaker_enabled:
                self._circuit_failure_count += 1
                self._circuit_last_failure = datetime.utcnow()

                # Check if we should open the circuit
                if self._circuit_failure_count >= self.config.failure_threshold:
                    logger.warning(
                        f"Bulkhead {self.name} circuit breaker opening after {self._circuit_failure_count} failures"
                    )

    def _is_circuit_open(self) -> bool:
        """Check if the circuit breaker is open."""
        if not self.config.circuit_breaker_enabled:
            return False

        if self._circuit_state == BulkheadState.CLOSED:
            return False

        # Check if reset timeout has passed
        if (self._circuit_last_failure and
            datetime.utcnow() - self._circuit_last_failure > timedelta(seconds=self.config.reset_timeout)):
            self._circuit_state = BulkheadState.HALF_OPEN
            # Reset for next trial
            self._circuit_failure_count = 0
            self._circuit_last_failure = None

        return self._circuit_state == BulkheadState.OPEN

    def reset_circuit(self):
        """Manually reset the circuit breaker."""
        self._circuit_state = BulkheadState.CLOSED
        self._circuit_failure_count = 0
        self._circuit_last_failure = None
        logger.info(f"Bulkhead {self.name} circuit breaker manually reset")

    def get_metrics(self) -> BulkheadMetrics:
        """Get current bulkhead metrics."""
        return self.metrics

    def get_status(self) -> Dict[str, Any]:
        """Get bulkhead status information."""
        return {
            "name": self.name,
            "state": self._circuit_state.value,
            "max_concurrent": self.config.max_concurrent,
            "current_concurrent": self.metrics.current_concurrent,
            "queue_size": self.config.queue_size,
            "available_slots": self.semaphore._value,
            "available_queue_slots": self.queue_semaphore._value,
            "metrics": {
                "total_requests": self.metrics.total_requests,
                "successful_requests": self.metrics.successful_requests,
                "failed_requests": self.metrics.failed_requests,
                "rejected_requests": self.metrics.rejected_requests,
                "max_concurrent_reached": self.metrics.max_concurrent_reached,
                "avg_response_time": self.metrics.avg_response_time,
                "failure_count": self._circuit_failure_count
            },
            "timestamp": datetime.utcnow().isoformat()
        }


class BulkheadService:
    """Service for managing multiple bulkheads."""

    def __init__(self):
        self._bulkheads: Dict[str, Bulkhead] = {}
        self._default_config = BulkheadConfig()

    def create_bulkhead(self, name: str, config: Optional[BulkheadConfig] = None) -> Bulkhead:
        """Create a new bulkhead with the given name and configuration.

        Args:
            name: Name of the bulkhead
            config: Configuration for the bulkhead (uses default if None)

        Returns:
            The created bulkhead
        """
        if config is None:
            config = self._default_config

        bulkhead = Bulkhead(name, config)
        self._bulkheads[name] = bulkhead
        logger.info(f"Created bulkhead: {name}")
        return bulkhead

    def get_bulkhead(self, name: str) -> Optional[Bulkhead]:
        """Get an existing bulkhead by name.

        Args:
            name: Name of the bulkhead

        Returns:
            The bulkhead if it exists, None otherwise
        """
        return self._bulkheads.get(name)

    def execute_in_bulkhead(self, bulkhead_name: str, operation: Callable, *args, **kwargs) -> T:
        """Execute an operation within a named bulkhead.

        Args:
            bulkhead_name: Name of the bulkhead to use
            operation: The operation to execute
            *args: Arguments for the operation
            **kwargs: Keyword arguments for the operation

        Returns:
            The result of the operation
        """
        bulkhead = self.get_bulkhead(bulkhead_name)
        if not bulkhead:
            raise ValueError(f"Bulkhead '{bulkhead_name}' does not exist")

        return bulkhead.execute(operation, *args, **kwargs)

    def get_all_metrics(self) -> Dict[str, BulkheadMetrics]:
        """Get metrics for all bulkheads.

        Returns:
            Dictionary mapping bulkhead names to their metrics
        """
        return {name: bulkhead.get_metrics() for name, bulkhead in self._bulkheads.items()}

    def get_all_statuses(self) -> Dict[str, Dict[str, Any]]:
        """Get status information for all bulkheads.

        Returns:
            Dictionary mapping bulkhead names to their status information
        """
        return {name: bulkhead.get_status() for name, bulkhead in self._bulkheads.items()}

    def reset_circuit(self, bulkhead_name: str):
        """Reset the circuit breaker for a specific bulkhead.

        Args:
            bulkhead_name: Name of the bulkhead
        """
        bulkhead = self.get_bulkhead(bulkhead_name)
        if bulkhead:
            bulkhead.reset_circuit()

    def reset_all_circuits(self):
        """Reset all circuit breakers."""
        for bulkhead in self._bulkheads.values():
            bulkhead.reset_circuit()


class DaprBulkheadService:
    """Service that integrates bulkhead patterns with Dapr service invocation."""

    def __init__(self, bulkhead_service: BulkheadService = None):
        self.bulkhead_service = bulkhead_service or BulkheadService()

    async def invoke_with_bulkhead(
        self,
        app_id: str,
        method: str,
        bulkhead_name: str,
        data: Optional[Dict[str, Any]] = None,
        content_type: str = "application/json",
        metadata: Optional[Dict[str, str]] = None,
        bulkhead_config: Optional[BulkheadConfig] = None
    ) -> Any:
        """Invoke a Dapr service within a bulkhead.

        Args:
            app_id: Target application ID
            method: Method to invoke
            bulkhead_name: Name of the bulkhead to use
            data: Request data
            content_type: Content type of the request
            metadata: Additional metadata
            bulkhead_config: Configuration for the bulkhead (creates if doesn't exist)

        Returns:
            Service response
        """
        # Create bulkhead if it doesn't exist
        if not self.bulkhead_service.get_bulkhead(bulkhead_name):
            self.bulkhead_service.create_bulkhead(bulkhead_name, bulkhead_config)

        async def operation():
            return await dapr_service_client.invoke_service(
                app_id=app_id,
                method=method,
                data=data,
                content_type=content_type,
                metadata=metadata
            )

        return await self.bulkhead_service.execute_in_bulkhead(bulkhead_name, operation)

    def get_bulkhead_metrics(self, bulkhead_name: str) -> Optional[BulkheadMetrics]:
        """Get metrics for a specific bulkhead."""
        bulkhead = self.bulkhead_service.get_bulkhead(bulkhead_name)
        return bulkhead.get_metrics() if bulkhead else None

    def get_all_bulkhead_metrics(self) -> Dict[str, BulkheadMetrics]:
        """Get metrics for all bulkheads."""
        return self.bulkhead_service.get_all_metrics()

    def get_bulkhead_status(self, bulkhead_name: str) -> Optional[Dict[str, Any]]:
        """Get status for a specific bulkhead."""
        bulkhead = self.bulkhead_service.get_bulkhead(bulkhead_name)
        return bulkhead.get_status() if bulkhead else None

    def get_all_bulkhead_statuses(self) -> Dict[str, Dict[str, Any]]:
        """Get statuses for all bulkheads."""
        return self.bulkhead_service.get_all_statuses()

    def reset_bulkhead_circuit(self, bulkhead_name: str):
        """Reset the circuit breaker for a specific bulkhead."""
        self.bulkhead_service.reset_circuit(bulkhead_name)


# Global instance for dependency injection
bulkhead_service = BulkheadService()
dapr_bulkhead_service = DaprBulkheadService(bulkhead_service)
