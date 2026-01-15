"""Timeout handling for service invocations.

This module provides timeout management for service calls to prevent hanging requests
and improve system responsiveness under load.
"""

import asyncio
import logging
import time
from typing import Any, Callable, Dict, Optional, TypeVar, Union
from datetime import datetime
from enum import Enum
from dataclasses import dataclass

from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)

T = TypeVar('T')


class TimeoutStrategy(Enum):
    """Types of timeout strategies."""

    FIXED = "fixed"
    EXPONENTIAL = "exponential"
    ADAPTIVE = "adaptive"


@dataclass
class TimeoutConfig:
    """Configuration for timeout behavior."""

    default_timeout: float = 30.0  # seconds
    max_timeout: float = 120.0  # seconds
    min_timeout: float = 1.0  # seconds
    strategy: TimeoutStrategy = TimeoutStrategy.FIXED
    exponential_base: float = 1.5  # base for exponential backoff
    adaptive_window: int = 10  # number of requests to consider for adaptive timeout


@dataclass
class TimeoutMetrics:
    """Metrics for timeout monitoring."""

    total_requests: int = 0
    timed_out_requests: int = 0
    avg_response_time: float = 0.0
    p95_response_time: float = 0.0
    p99_response_time: float = 0.0
    last_updated: Optional[datetime] = None


class TimeoutService:
    """Service for managing timeouts in service invocations."""

    def __init__(self, config: TimeoutConfig = None):
        self.config = config or TimeoutConfig()
        self.metrics = TimeoutMetrics()
        self._response_times: list[float] = []
        self._lock = asyncio.Lock()

    async def invoke_with_timeout(
        self,
        app_id: str,
        method: str,
        data: Optional[Dict[str, Any]] = None,
        content_type: str = "application/json",
        metadata: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None
    ) -> Any:
        """Invoke a service with timeout protection.

        Args:
            app_id: Target application ID
            method: Method to invoke
            data: Request data
            content_type: Content type of the request
            metadata: Additional metadata
            timeout: Optional timeout override (uses config if None)

        Returns:
            Service response or raises TimeoutError

        Raises:
            asyncio.TimeoutError: If request times out
            HTTPException: If service invocation fails
        """
        calculated_timeout = timeout or await self.calculate_timeout()

        start_time = time.time()
        try:
            # Use asyncio.wait_for to enforce timeout
            result = await asyncio.wait_for(
                dapr_service_client.invoke_service(
                    app_id=app_id,
                    method=method,
                    data=data,
                    content_type=content_type,
                    metadata=metadata
                ),
                timeout=calculated_timeout
            )

            response_time = time.time() - start_time
            await self._record_success(response_time)

            return result

        except asyncio.TimeoutError:
            response_time = time.time() - start_time
            await self._record_timeout(response_time)

            logger.warning(
                f"Service invocation timed out after {calculated_timeout}s: "
                f"{app_id}/{method}"
            )
            raise HTTPException(
                status_code=status.HTTP_408_REQUEST_TIMEOUT,
                detail=f"Service call to {app_id}/{method} timed out after {calculated_timeout}s"
            )

        except Exception as e:
            response_time = time.time() - start_time
            await self._record_error(response_time)

            logger.error(f"Service invocation failed: {str(e)}")
            raise

    async def calculate_timeout(self) -> float:
        """Calculate appropriate timeout based on strategy and historical data.

        Returns:
            Calculated timeout value in seconds
        """
        async with self._lock:
            if self.config.strategy == TimeoutStrategy.FIXED:
                return self.config.default_timeout

            elif self.config.strategy == TimeoutStrategy.EXPONENTIAL:
                # Base timeout on historical average with exponential factor
                if self.metrics.avg_response_time > 0:
                    calculated = self.metrics.avg_response_time * self.config.exponential_base
                    return min(calculated, self.config.max_timeout)
                return self.config.default_timeout

            elif self.config.strategy == TimeoutStrategy.ADAPTIVE:
                # Use adaptive timeout based on recent response times
                if len(self._response_times) >= self.config.adaptive_window:
                    # Calculate 95th percentile
                    sorted_times = sorted(self._response_times)
                    p95_idx = int(0.95 * len(sorted_times))
                    adaptive_timeout = sorted_times[min(p95_idx, len(sorted_times) - 1)]

                    # Add buffer to handle variability
                    buffered_timeout = adaptive_timeout * 1.5
                    return min(buffered_timeout, self.config.max_timeout)

                return self.config.default_timeout

            else:
                return self.config.default_timeout

    async def _record_success(self, response_time: float):
        """Record a successful request with its response time."""
        async with self._lock:
            self.metrics.total_requests += 1
            self._response_times.append(response_time)

            # Keep only recent response times
            if len(self._response_times) > self.config.adaptive_window * 2:
                self._response_times = self._response_times[-self.config.adaptive_window:]

            # Update metrics
            if self.metrics.total_requests == 1:
                self.metrics.avg_response_time = response_time
            else:
                # Use exponential moving average
                alpha = 0.1
                self.metrics.avg_response_time = (
                    alpha * response_time +
                    (1 - alpha) * self.metrics.avg_response_time
                )

            self.metrics.last_updated = datetime.utcnow()

    async def _record_timeout(self, response_time: float):
        """Record a timed-out request."""
        async with self._lock:
            self.metrics.timed_out_requests += 1
            self.metrics.total_requests += 1
            self.metrics.last_updated = datetime.utcnow()

            logger.info(
                f"Timeout recorded. Total: {self.metrics.total_requests}, "
                f"Timeouts: {self.metrics.timed_out_requests}, "
                f"Rate: {(self.metrics.timed_out_requests/self.metrics.total_requests)*100:.2f}%"
            )

    async def _record_error(self, response_time: float):
        """Record an error (but not timeout)."""
        async with self._lock:
            self.metrics.total_requests += 1
            self.metrics.last_updated = datetime.utcnow()

    def get_metrics(self) -> TimeoutMetrics:
        """Get current timeout metrics.

        Returns:
            Current timeout metrics
        """
        return self.metrics

    async def get_adaptive_timeout_hint(self) -> Dict[str, float]:
        """Get hints for adaptive timeout configuration.

        Returns:
            Dictionary with timeout recommendations
        """
        async with self._lock:
            if not self._response_times:
                return {
                    "recommended_timeout": self.config.default_timeout,
                    "avg_response_time": 0,
                    "min_response_time": 0,
                    "max_response_time": 0
                }

            sorted_times = sorted(self._response_times)
            avg_time = sum(self._response_times) / len(self._response_times)

            return {
                "recommended_timeout": avg_time * 2,  # 2x average as recommendation
                "avg_response_time": avg_time,
                "min_response_time": sorted_times[0],
                "max_response_time": sorted_times[-1],
                "sample_size": len(self._response_times)
            }

    def update_config(self, new_config: TimeoutConfig):
        """Update timeout configuration.

        Args:
            new_config: New timeout configuration
        """
        self.config = new_config
        logger.info("Timeout configuration updated")


class DaprTimeoutService:
    """Service that integrates timeout handling with Dapr service invocation."""

    def __init__(self, timeout_service: TimeoutService = None):
        self.timeout_service = timeout_service or TimeoutService()

    async def invoke_with_timeout(
        self,
        app_id: str,
        method: str,
        data: Optional[Dict[str, Any]] = None,
        content_type: str = "application/json",
        metadata: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None
    ) -> Any:
        """Invoke a Dapr service with timeout protection."""
        return await self.timeout_service.invoke_with_timeout(
            app_id=app_id,
            method=method,
            data=data,
            content_type=content_type,
            metadata=metadata,
            timeout=timeout
        )

    def get_timeout_metrics(self) -> TimeoutMetrics:
        """Get timeout metrics."""
        return self.timeout_service.get_metrics()

    async def get_timeout_recommendations(self) -> Dict[str, float]:
        """Get timeout recommendations."""
        return await self.timeout_service.get_adaptive_timeout_hint()

    def update_timeout_config(self, config: TimeoutConfig):
        """Update timeout configuration."""
        self.timeout_service.update_config(config)


# Global instance for dependency injection
timeout_service = TimeoutService()
dapr_timeout_service = DaprTimeoutService(timeout_service)
