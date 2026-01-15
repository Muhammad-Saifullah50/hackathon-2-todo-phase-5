"""Retry service with exponential backoff using Dapr resiliency patterns.

This module provides resilient service invocation with configurable retry strategies,
exponential backoff, jitter, and circuit breaker patterns for handling network issues.
"""

import asyncio
import logging
import random
import time
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Optional, TypeVar, Generic
from enum import Enum
from datetime import datetime

from dapr.clients.exceptions import DaprInternalError
from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)

T = TypeVar('T')


class RetryPolicy(Enum):
    """Types of retry policies available."""

    EXPONENTIAL_BACKOFF = "exponential_backoff"
    CONSTANT_BACKOFF = "constant_backoff"
    LINEAR_BACKOFF = "linear_backoff"


class CircuitState(Enum):
    """States of the circuit breaker."""

    CLOSED = "closed"      # Normal operation
    OPEN = "open"          # Tripped, requests blocked
    HALF_OPEN = "half_open"  # Testing if circuit should close


class RetryConfig:
    """Configuration for retry behavior."""

    def __init__(
        self,
        max_retries: int = 3,
        base_delay: float = 1.0,  # seconds
        max_delay: float = 60.0,  # seconds
        backoff_multiplier: float = 2.0,
        jitter_factor: float = 0.1,  # 10% jitter
        retryable_status_codes: Optional[list[int]] = None,
        retryable_exceptions: Optional[list[type]] = None
    ):
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.backoff_multiplier = backoff_multiplier
        self.jitter_factor = jitter_factor
        self.retryable_status_codes = retryable_status_codes or [408, 429, 500, 502, 503, 504]
        self.retryable_exceptions = retryable_exceptions or [DaprInternalError, ConnectionError]


class CircuitBreakerConfig:
    """Configuration for circuit breaker behavior."""

    def __init__(
        self,
        failure_threshold: int = 5,
        timeout: float = 60.0,  # seconds
        recovery_timeout: float = 30.0  # seconds to wait before half-open
    ):
        self.failure_threshold = failure_threshold
        self.timeout = timeout
        self.recovery_timeout = recovery_timeout


class RetryService(ABC):
    """Abstract base class for retry service implementations."""

    @abstractmethod
    async def execute_with_retry(self, operation: Callable, *args, **kwargs) -> Any:
        """Execute an operation with retry logic."""
        pass


class ExponentialBackoffRetryService(RetryService):
    """Implementation of retry service with exponential backoff."""

    def __init__(self, config: RetryConfig):
        self.config = config

    async def execute_with_retry(self, operation: Callable, *args, **kwargs) -> Any:
        """Execute an operation with exponential backoff retry logic."""
        last_exception = None

        for attempt in range(self.config.max_retries + 1):
            try:
                result = await operation(*args, **kwargs)
                return result
            except Exception as e:
                last_exception = e

                # Check if this exception should be retried
                should_retry = self._should_retry(e)

                if not should_retry or attempt >= self.config.max_retries:
                    logger.error(f"Operation failed after {attempt} attempts: {str(e)}")
                    raise e

                # Calculate delay with exponential backoff and jitter
                delay = self._calculate_delay(attempt)
                logger.warning(f"Attempt {attempt + 1} failed: {str(e)}. Retrying in {delay:.2f}s...")

                await asyncio.sleep(delay)

        # This should not be reached, but included for completeness
        if last_exception:
            raise last_exception

    def _should_retry(self, exception: Exception) -> bool:
        """Determine if an exception should trigger a retry."""
        # Check if it's a retryable exception
        if isinstance(exception, tuple(self.config.retryable_exceptions)):
            return True

        # Check if it's an HTTP exception with retryable status code
        if isinstance(exception, HTTPException):
            return exception.status_code in self.config.retryable_status_codes

        return False

    def _calculate_delay(self, attempt: int) -> float:
        """Calculate delay with exponential backoff and jitter."""
        # Exponential backoff: base_delay * multiplier^attempt
        base_delay = min(
            self.config.base_delay * (self.config.backoff_multiplier ** attempt),
            self.config.max_delay
        )

        # Add jitter to prevent thundering herd
        jitter = base_delay * self.config.jitter_factor * random.uniform(-1, 1)
        delay = max(0, base_delay + jitter)

        return delay


class CircuitBreaker:
    """Circuit breaker implementation for service resilience."""

    def __init__(self, config: CircuitBreakerConfig):
        self.config = config
        self.state = CircuitState.CLOSED
        self.failure_count = 0
        self.last_failure_time: Optional[datetime] = None
        self.success_after_half_open = False

    async def call(self, operation: Callable, *args, **kwargs) -> Any:
        """Call an operation through the circuit breaker."""
        current_time = datetime.utcnow()

        # Check if we should attempt to close the circuit
        await self._attempt_reset_if_needed(current_time)

        # If circuit is open, fail fast
        if self.state == CircuitState.OPEN:
            logger.warning("Circuit breaker is OPEN, failing fast")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Service temporarily unavailable due to circuit breaker"
            )

        try:
            result = await operation(*args, **kwargs)

            # Record success
            self._record_success()
            return result

        except Exception as e:
            # Record failure
            await self._record_failure(current_time)
            raise e

    def _record_success(self):
        """Record a successful operation."""
        if self.state == CircuitState.HALF_OPEN:
            # Success in half-open state closes the circuit
            self.state = CircuitState.CLOSED
            self.failure_count = 0
            self.success_after_half_open = True
            logger.info("Circuit breaker CLOSED after successful request")
        elif self.state == CircuitState.CLOSED:
            # Reset failure count on success when closed
            self.failure_count = 0

    async def _record_failure(self, current_time: datetime):
        """Record a failed operation."""
        self.failure_count += 1
        self.last_failure_time = current_time

        # Open circuit if threshold reached
        if self.failure_count >= self.config.failure_threshold:
            self.state = CircuitState.OPEN
            logger.warning(f"Circuit breaker OPENED after {self.failure_count} failures")

    async def _attempt_reset_if_needed(self, current_time: datetime):
        """Attempt to reset the circuit if in open state and timeout has passed."""
        if (self.state == CircuitState.OPEN and
            self.last_failure_time and
            (current_time - self.last_failure_time).total_seconds() >= self.config.recovery_timeout):

            self.state = CircuitState.HALF_OPEN
            self.success_after_half_open = False
            logger.info("Circuit breaker moved to HALF_OPEN state")


class ResilientServiceClient:
    """Client for making resilient service calls with retry and circuit breaker patterns."""

    def __init__(
        self,
        dapr_client=None,
        retry_config: Optional[RetryConfig] = None,
        circuit_breaker_config: Optional[CircuitBreakerConfig] = None
    ):
        self.dapr_client = dapr_client or dapr_service_client
        self.retry_config = retry_config or RetryConfig()
        self.circuit_breaker_config = circuit_breaker_config or CircuitBreakerConfig()
        self._circuit_breakers: Dict[str, CircuitBreaker] = {}

    def get_circuit_breaker(self, service_id: str) -> CircuitBreaker:
        """Get or create a circuit breaker for a specific service."""
        if service_id not in self._circuit_breakers:
            self._circuit_breakers[service_id] = CircuitBreaker(self.circuit_breaker_config)
        return self._circuit_breakers[service_id]

    async def invoke_service_with_resilience(
        self,
        app_id: str,
        method: str,
        data: Optional[Dict[str, Any]] = None,
        content_type: str = "application/json",
        metadata: Optional[Dict[str, str]] = None
    ) -> Any:
        """Invoke a service with retry and circuit breaker resilience patterns."""
        circuit_breaker = self.get_circuit_breaker(app_id)
        retry_service = ExponentialBackoffRetryService(self.retry_config)

        async def operation():
            return await self.dapr_client.invoke_service(
                app_id=app_id,
                method=method,
                data=data,
                content_type=content_type,
                metadata=metadata
            )

        # Wrap the operation with circuit breaker and retry logic
        async def resilient_operation():
            return await circuit_breaker.call(retry_service.execute_with_retry, operation)

        return await resilient_operation()

    async def execute_with_custom_retry(
        self,
        operation: Callable,
        service_id: str,
        retry_config: Optional[RetryConfig] = None
    ) -> Any:
        """Execute a custom operation with resilience patterns."""
        config = retry_config or self.retry_config
        circuit_breaker = self.get_circuit_breaker(service_id)
        retry_service = ExponentialBackoffRetryService(config)

        async def resilient_operation():
            return await circuit_breaker.call(retry_service.execute_with_retry, operation)

        return await resilient_operation()


# Global instance for dependency injection
resilient_service_client = ResilientServiceClient()
