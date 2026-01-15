"""Circuit breaker implementation using Dapr resiliency configuration.

This module provides circuit breaker patterns for service communication
to prevent cascading failures and improve system resilience.
"""

import asyncio
import logging
import time
from typing import Any, Callable, Dict, Optional, List
from enum import Enum
from datetime import datetime, timedelta
from dataclasses import dataclass
from threading import Lock

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)


class CircuitState(Enum):
    """Possible states of the circuit breaker."""

    CLOSED = "closed"      # Normal operation, requests pass through
    OPEN = "open"          # Tripped, requests are blocked
    HALF_OPEN = "half_open"  # Testing state, allowing limited requests


@dataclass
class CircuitMetrics:
    """Metrics for circuit breaker monitoring."""

    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    last_failure_time: Optional[datetime] = None
    failure_rate: float = 0.0
    last_request_time: Optional[datetime] = None


class CircuitBreakerConfig:
    """Configuration for circuit breaker behavior."""

    def __init__(
        self,
        failure_threshold: int = 5,
        failure_percentage_threshold: float = 0.5,  # 50% failure rate
        timeout: float = 60.0,  # seconds to stay open
        recovery_timeout: float = 30.0,  # seconds in half-open before closing
        volume_threshold: int = 10,  # min requests to calculate failure rate
        name: str = "default"
    ):
        self.failure_threshold = failure_threshold
        self.failure_percentage_threshold = failure_percentage_threshold
        self.timeout = timeout
        self.recovery_timeout = recovery_timeout
        self.volume_threshold = volume_threshold
        self.name = name


class CircuitBreaker:
    """Circuit breaker implementation for service resilience."""

    def __init__(self, config: CircuitBreakerConfig):
        self.config = config
        self.state = CircuitState.CLOSED
        self.failure_count = 0
        self.success_count = 0
        self.total_count = 0
        self.last_failure_time: Optional[datetime] = None
        self.open_since: Optional[datetime] = None
        self.metrics = CircuitMetrics()
        self._lock = Lock()  # Thread-safe operations

    def call(self, func: Callable, *args, **kwargs) -> Any:
        """Call a function through the circuit breaker (synchronous)."""
        return asyncio.run(self.acall(func, *args, **kwargs))

    async def acall(self, func: Callable, *args, **kwargs) -> Any:
        """Call a function through the circuit breaker (asynchronous)."""
        self._update_state_if_needed()

        if self.state == CircuitState.OPEN:
            self.metrics.total_requests += 1
            self.metrics.last_request_time = datetime.utcnow()
            logger.warning(f"Circuit breaker {self.config.name} is OPEN, rejecting request")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Service temporarily unavailable: circuit breaker {self.config.name} is open"
            )

        try:
            result = await func(*args, **kwargs)
            self._record_success()
            return result
        except Exception as e:
            self._record_failure()
            raise e

    def _record_success(self):
        """Record a successful operation."""
        with self._lock:
            self.success_count += 1
            self.total_count += 1
            self.metrics.successful_requests += 1
            self.metrics.total_requests += 1
            self.metrics.last_request_time = datetime.utcnow()

            if self.state == CircuitState.HALF_OPEN:
                # Success in half-open state closes the circuit
                self._close_circuit()
                logger.info(f"Circuit breaker {self.config.name} CLOSED after successful request")
            elif self.state == CircuitState.CLOSED:
                # Reset failure count on success when closed
                self.failure_count = 0

    def _record_failure(self):
        """Record a failed operation."""
        with self._lock:
            self.failure_count += 1
            self.total_count += 1
            self.metrics.failed_requests += 1
            self.metrics.total_requests += 1
            self.last_failure_time = datetime.utcnow()
            self.metrics.last_failure_time = datetime.utcnow()

            # Check if we should open the circuit
            if self._should_open_circuit():
                self._open_circuit()

    def _should_open_circuit(self) -> bool:
        """Determine if the circuit should be opened."""
        # Check absolute failure threshold
        if self.failure_count >= self.config.failure_threshold:
            return True

        # Check failure percentage if we have enough volume
        if self.total_count >= self.config.volume_threshold:
            failure_rate = self.failure_count / self.total_count
            if failure_rate >= self.config.failure_percentage_threshold:
                return True

        return False

    def _open_circuit(self):
        """Open the circuit breaker."""
        with self._lock:
            self.state = CircuitState.OPEN
            self.open_since = datetime.utcnow()
            logger.warning(
                f"Circuit breaker {self.config.name} OPENED: "
                f"{self.failure_count} failures out of {self.total_count} requests"
            )

    def _close_circuit(self):
        """Close the circuit breaker."""
        with self._lock:
            self.state = CircuitState.CLOSED
            self.failure_count = 0
            self.success_count = 0
            self.total_count = 0
            self.open_since = None
            logger.info(f"Circuit breaker {self.config.name} CLOSED")

    def _attempt_reset(self):
        """Attempt to reset the circuit breaker to half-open."""
        with self._lock:
            self.state = CircuitState.HALF_OPEN
            logger.info(f"Circuit breaker {self.config.name} moved to HALF_OPEN")

    def _update_state_if_needed(self):
        """Update the circuit breaker state based on elapsed time."""
        if self.state == CircuitState.OPEN:
            if (datetime.utcnow() - self.open_since).total_seconds() >= self.config.timeout:
                self._attempt_reset()

    def get_metrics(self) -> CircuitMetrics:
        """Get current circuit breaker metrics."""
        with self._lock:
            # Calculate failure rate
            if self.total_count > 0:
                self.metrics.failure_rate = self.failure_count / self.total_count
            else:
                self.metrics.failure_rate = 0.0

            # Create a copy to avoid race conditions
            return CircuitMetrics(
                total_requests=self.metrics.total_requests,
                successful_requests=self.metrics.successful_requests,
                failed_requests=self.metrics.failed_requests,
                last_failure_time=self.metrics.last_failure_time,
                failure_rate=self.metrics.failure_rate,
                last_request_time=self.metrics.last_request_time
            )

    def force_close(self):
        """Force the circuit breaker to close."""
        with self._lock:
            self._close_circuit()

    def force_open(self):
        """Force the circuit breaker to open."""
        with self._lock:
            self.state = CircuitState.OPEN
            self.open_since = datetime.utcnow()


class CircuitBreakerRegistry:
    """Registry to manage multiple circuit breakers."""

    def __init__(self):
        self._breakers: Dict[str, CircuitBreaker] = {}

    def get_circuit_breaker(self, name: str, config: Optional[CircuitBreakerConfig] = None) -> CircuitBreaker:
        """Get or create a circuit breaker by name."""
        if name not in self._breakers:
            if config is None:
                config = CircuitBreakerConfig(name=name)
            else:
                config.name = name
            self._breakers[name] = CircuitBreaker(config)

        return self._breakers[name]

    def get_all_metrics(self) -> Dict[str, CircuitMetrics]:
        """Get metrics for all circuit breakers."""
        return {name: breaker.get_metrics() for name, breaker in self._breakers.items()}

    def force_close_all(self):
        """Force all circuit breakers to close."""
        for breaker in self._breakers.values():
            breaker.force_close()

    def force_open_all(self, names: Optional[List[str]] = None):
        """Force all or specific circuit breakers to open."""
        if names is None:
            for breaker in self._breakers.values():
                breaker.force_open()
        else:
            for name in names:
                if name in self._breakers:
                    self._breakers[name].force_open()


class DaprCircuitBreakerService:
    """Service that integrates circuit breaker patterns with Dapr service invocation."""

    def __init__(self, circuit_breaker_registry: Optional[CircuitBreakerRegistry] = None):
        self.registry = circuit_breaker_registry or CircuitBreakerRegistry()

    async def invoke_with_circuit_breaker(
        self,
        app_id: str,
        method: str,
        data: Optional[Dict[str, Any]] = None,
        content_type: str = "application/json",
        metadata: Optional[Dict[str, str]] = None,
        circuit_config: Optional[CircuitBreakerConfig] = None
    ) -> Any:
        """Invoke a service with circuit breaker protection."""
        from src.services.dapr_client import dapr_service_client

        circuit_breaker = self.registry.get_circuit_breaker(app_id, circuit_config)

        async def operation():
            return await dapr_service_client.invoke_service(
                app_id=app_id,
                method=method,
                data=data,
                content_type=content_type,
                metadata=metadata
            )

        return await circuit_breaker.acall(operation)

    def get_circuit_metrics(self, app_id: str) -> CircuitMetrics:
        """Get metrics for a specific circuit breaker."""
        circuit_breaker = self.registry.get_circuit_breaker(app_id)
        return circuit_breaker.get_metrics()

    def get_all_circuit_metrics(self) -> Dict[str, CircuitMetrics]:
        """Get metrics for all circuit breakers."""
        return self.registry.get_all_metrics()

    def force_close_circuit(self, app_id: str):
        """Force close a specific circuit breaker."""
        circuit_breaker = self.registry.get_circuit_breaker(app_id)
        circuit_breaker.force_close()


# Global instances for dependency injection
circuit_breaker_registry = CircuitBreakerRegistry()
dapr_circuit_breaker_service = DaprCircuitBreakerService(circuit_breaker_registry)
