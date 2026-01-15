"""Fallback mechanisms for service invocation failures.

This module provides graceful degradation strategies when service invocations fail,
ensuring application availability while maintaining security best practices.
"""

import asyncio
import logging
import os
from typing import Any, Callable, Dict, Optional, List, Union
from datetime import datetime, timedelta
from enum import Enum
from dataclasses import dataclass

from fastapi import HTTPException, status
from pydantic import BaseModel

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class FallbackStrategy(Enum):
    """Types of fallback strategies for service invocation."""

    CACHED_RESPONSE = "cached_response"
    DEFAULT_RESPONSE = "default_response"
    ALTERNATIVE_SERVICE = "alternative_service"
    DEGRADED_MODE = "degraded_mode"
    STUB_RESPONSE = "stub_response"
    ERROR = "error"


@dataclass
class FallbackConfig:
    """Configuration for fallback behavior."""

    strategy: FallbackStrategy
    fallback_response: Optional[Dict[str, Any]] = None
    cache_duration: int = 300  # Cache fallback responses for 5 minutes
    max_retries: int = 3
    retry_delay: float = 1.0  # seconds
    enable_circuit_breaker: bool = True
    circuit_breaker_threshold: int = 5


class FallbackResponse(BaseModel):
    """Response model for fallback operations."""

    success: bool
    data: Optional[Dict[str, Any]] = None
    fallback_used: bool = False
    strategy_used: Optional[str] = None
    error_message: Optional[str] = None


class FallbackService:
    """Service for handling service invocation fallbacks.

    This service provides:
    - Graceful degradation when service invocations fail
    - Multiple fallback strategies
    - Cached responses for performance
    - Circuit breaker pattern to prevent cascading failures
    - Monitoring and alerting for fallback usage
    """

    def __init__(self):
        """Initialize fallback service."""
        self._fallback_cache: Dict[str, tuple[Dict[str, Any], datetime]] = {}
        self._circuit_breaker_states: Dict[str, Dict[str, Any]] = {}
        self._fallback_usage_stats: Dict[str, int] = {}
        self._degraded_services: List[str] = []

    async def invoke_with_fallback(
        self,
        app_id: str,
        method: str,
        data: Optional[Dict[str, Any]] = None,
        content_type: str = "application/json",
        metadata: Optional[Dict[str, str]] = None,
        fallback_config: FallbackConfig = None,
        alternative_app_id: Optional[str] = None
    ) -> FallbackResponse:
        """Invoke a service with fallback mechanisms.

        Args:
            app_id: Target application ID
            method: Method to invoke
            data: Request data
            content_type: Content type of the request
            metadata: Additional metadata
            fallback_config: Configuration for fallback behavior
            alternative_app_id: Optional alternative service ID

        Returns:
            FallbackResponse with success status and data
        """
        if fallback_config is None:
            fallback_config = FallbackConfig(strategy=FallbackStrategy.DEFAULT_RESPONSE)

        # Check circuit breaker state
        if self._is_circuit_open(app_id):
            fallback_response = await self._get_cached_fallback(app_id)
            if fallback_response:
                await self._record_fallback_usage(app_id, "circuit_breaker")
                logger.warning(f"Circuit breaker open for {app_id}, returning cached response")
                return FallbackResponse(
                    success=True,
                    data=fallback_response,
                    fallback_used=True,
                    strategy_used="circuit_breaker"
                )

        try:
            # Primary service invocation
            result = await dapr_service_client.invoke_service(
                app_id=app_id,
                method=method,
                data=data,
                content_type=content_type,
                metadata=metadata
            )

            # Reset circuit breaker on success
            self._reset_circuit_breaker(app_id)

            return FallbackResponse(
                success=True,
                data=result,
                fallback_used=False
            )

        except Exception as e:
            logger.error(f"Service invocation failed for {app_id}/{method}: {e}")

            # Apply fallback strategy
            fallback_result = await self._apply_fallback(
                app_id=app_id,
                method=method,
                data=data,
                fallback_config=fallback_config,
                alternative_app_id=alternative_app_id,
                error=e
            )

            # Record fallback usage
            await self._record_fallback_usage(app_id, fallback_config.strategy.value)

            # Open circuit breaker on repeated failures
            if self._should_open_circuit(app_id):
                self._open_circuit_breaker(app_id)

            return FallbackResponse(
                success=True,
                data=fallback_result,
                fallback_used=True,
                strategy_used=fallback_config.strategy.value,
                error_message=str(e)
            )

    async def _apply_fallback(
        self,
        app_id: str,
        method: str,
        data: Optional[Dict[str, Any]],
        fallback_config: FallbackConfig,
        alternative_app_id: Optional[str],
        error: Exception
    ) -> Optional[Dict[str, Any]]:
        """Apply the configured fallback strategy.

        Args:
            app_id: Target application ID
            method: Method that failed
            data: Request data
            fallback_config: Configuration for fallback behavior
            alternative_app_id: Optional alternative service ID
            error: Original error that triggered fallback

        Returns:
            Fallback response data or None
        """
        strategy = fallback_config.strategy

        if strategy == FallbackStrategy.CACHED_RESPONSE:
            # Try to get from cache
            cached_response = await self._get_cached_fallback(app_id)
            if cached_response:
                logger.info(f"Using cached response for {app_id}")
                return cached_response

        elif strategy == FallbackStrategy.DEFAULT_RESPONSE:
            # Use the configured default response
            if fallback_config.fallback_response:
                logger.info(f"Using default response for {app_id}")
                await self._cache_fallback_response(app_id, fallback_config.fallback_response, fallback_config.cache_duration)
                return fallback_config.fallback_response

        elif strategy == FallbackStrategy.ALTERNATIVE_SERVICE and alternative_app_id:
            # Try alternative service
            try:
                alt_result = await dapr_service_client.invoke_service(
                    app_id=alternative_app_id,
                    method=method,
                    data=data
                )
                logger.info(f"Using alternative service {alternative_app_id} for {app_id}")
                await self._cache_fallback_response(app_id, alt_result, fallback_config.cache_duration)
                return alt_result
            except Exception as alt_error:
                logger.warning(f"Alternative service fallback failed: {alt_error}")

        elif strategy == FallbackStrategy.STUB_RESPONSE:
            # Return a stub response
            stub_response = {
                "status": "degraded",
                "message": f"Service {app_id} temporarily unavailable",
                "timestamp": datetime.utcnow().isoformat(),
                "original_error": str(error)
            }
            logger.info(f"Returning stub response for {app_id}")
            await self._cache_fallback_response(app_id, stub_response, fallback_config.cache_duration)
            return stub_response

        elif strategy == FallbackStrategy.DEGRADED_MODE:
            # Enable degraded mode for this service
            if app_id not in self._degraded_services:
                self._degraded_services.append(app_id)

            # Return minimal response indicating degraded mode
            degraded_response = {
                "status": "degraded",
                "service": app_id,
                "message": "Service operating in degraded mode",
                "features_available": ["basic_operations"],
                "features_unavailable": ["advanced_features"],
                "timestamp": datetime.utcnow().isoformat()
            }
            logger.info(f"Service {app_id} in degraded mode")
            await self._cache_fallback_response(app_id, degraded_response, fallback_config.cache_duration)
            return degraded_response

        elif strategy == FallbackStrategy.ERROR:
            # No fallback, raise error
            logger.error(f"No fallback available for {app_id}, raising error")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Service {app_id} unavailable and no fallback configured: {str(error)}"
            )

        return fallback_config.fallback_response

    async def _cache_fallback_response(self, app_id: str, response: Dict[str, Any], duration: int) -> None:
        """Cache a fallback response.

        Args:
            app_id: Service ID to cache for
            response: Response to cache
            duration: Duration in seconds
        """
        expiry = datetime.utcnow() + timedelta(seconds=duration)
        self._fallback_cache[app_id] = (response, expiry)
        logger.debug(f"Cached fallback response for {app_id} (expires in {duration}s)")

    async def _get_cached_fallback(self, app_id: str) -> Optional[Dict[str, Any]]:
        """Get a cached fallback response.

        Args:
            app_id: Service ID to retrieve for

        Returns:
            Cached response or None if expired/not found
        """
        if app_id in self._fallback_cache:
            response, expiry = self._fallback_cache[app_id]
            if datetime.utcnow() < expiry:
                return response
            else:
                # Remove expired entry
                del self._fallback_cache[app_id]

        return None

    def _is_circuit_open(self, app_id: str) -> bool:
        """Check if circuit breaker is open for a service.

        Args:
            app_id: Service ID to check

        Returns:
            True if circuit is open (breaker tripped)
        """
        circuit_state = self._circuit_breaker_states.get(app_id, {})
        opened_at = circuit_state.get("opened_at")
        if not opened_at:
            return False

        # Circuit opens for 60 seconds by default
        open_duration = circuit_state.get("duration", 60)
        return (datetime.utcnow() - opened_at).seconds < open_duration

    def _open_circuit_breaker(self, app_id: str) -> None:
        """Open circuit breaker for a service.

        Args:
            app_id: Service ID to open circuit for
        """
        self._circuit_breaker_states[app_id] = {
            "opened_at": datetime.utcnow(),
            "duration": 60,  # Open for 60 seconds
            "failure_count": self._circuit_breaker_states.get(app_id, {}).get("failure_count", 0) + 1
        }
        logger.warning(f"Circuit breaker opened for {app_id}")

    def _reset_circuit_breaker(self, app_id: str) -> None:
        """Reset circuit breaker for a service.

        Args:
            app_id: Service ID to reset circuit for
        """
        if app_id in self._circuit_breaker_states:
            del self._circuit_breaker_states[app_id]
        logger.debug(f"Circuit breaker reset for {app_id}")

    def _should_open_circuit(self, app_id: str) -> bool:
        """Check if circuit breaker should be opened for a service.

        Args:
            app_id: Service ID to check

        Returns:
            True if circuit should be opened
        """
        circuit_state = self._circuit_breaker_states.get(app_id, {})
        failure_count = circuit_state.get("failure_count", 0)

        # Open circuit after 3 consecutive failures
        return failure_count >= 2

    async def _record_fallback_usage(self, app_id: str, strategy_used: str) -> None:
        """Record fallback usage statistics.

        Args:
            app_id: Service ID that used fallback
            strategy_used: Strategy that was used
        """
        stat_key = f"{app_id}_{strategy_used}"
        self._fallback_usage_stats[stat_key] = self._fallback_usage_stats.get(stat_key, 0) + 1

        logger.info(f"Fallback used for {app_id} with strategy {strategy_used}")

    def get_fallback_statistics(self) -> Dict[str, Any]:
        """Get fallback usage statistics.

        Returns:
            Dictionary with fallback usage statistics
        """
        return {
            "usage_stats": self._fallback_usage_stats.copy(),
            "circuit_states": {
                app_id: {
                    "opened": self._is_circuit_open(app_id),
                    "failure_count": self._circuit_breaker_states.get(app_id, {}).get("failure_count", 0)
                }
                for app_id in self._circuit_breaker_states.keys()
            },
            "degraded_services": self._degraded_services.copy(),
            "cache_size": len(self._fallback_cache),
            "timestamp": datetime.utcnow().isoformat()
        }

    def clear_cache(self) -> None:
        """Clear the fallback cache."""
        self._fallback_cache.clear()
        logger.info("Fallback cache cleared")

    def clear_degraded_services(self) -> None:
        """Clear the degraded services list."""
        self._degraded_services.clear()
        logger.info("Degraded services list cleared")

    def is_service_degraded(self, app_id: str) -> bool:
        """Check if a service is in degraded mode.

        Args:
            app_id: Service ID to check

        Returns:
            True if service is in degraded mode
        """
        return app_id in self._degraded_services

    def get_degraded_services(self) -> List[str]:
        """Get list of services in degraded mode.

        Returns:
            List of service IDs in degraded mode
        """
        return self._degraded_services.copy()


# Global instance for dependency injection
fallback_service = FallbackService()
