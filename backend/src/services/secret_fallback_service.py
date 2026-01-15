"""Fallback mechanisms for secret retrieval failures.

This module provides fallback strategies when Dapr secret retrieval fails,
ensuring application availability while maintaining security best practices.
"""

import logging
import os
from typing import Dict, Any, Optional, Callable
from datetime import datetime, timedelta
from enum import Enum

from fastapi import HTTPException, status
from pydantic import BaseModel

from src.services.secret_service import SecretService
from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class FallbackStrategy(Enum):
    """Types of fallback strategies for secret retrieval."""

    ENVIRONMENT_VARIABLE = "env_var"
    DEFAULT_VALUE = "default_value"
    CACHED_VALUE = "cached_value"
    ALTERNATIVE_STORE = "alternative_store"
    ERROR = "error"


class FallbackConfig(BaseModel):
    """Configuration for fallback behavior."""

    strategy: FallbackStrategy
    fallback_value: Optional[str] = None
    cache_duration: int = 300  # Cache fallback values for 5 minutes
    max_retries: int = 3
    retry_delay: float = 1.0  # seconds


class SecretFallbackService:
    """Service for handling secret retrieval fallbacks.

    This service provides:
    - Graceful degradation when Dapr secrets are unavailable
    - Multiple fallback strategies
    - Cached values for performance
    - Circuit breaker pattern to prevent cascading failures
    - Monitoring and alerting for fallback usage
    """

    def __init__(self, secret_service: SecretService = None, dapr_client=None):
        """Initialize fallback service.

        Args:
            secret_service: Instance of secret service for primary retrieval
            dapr_client: Dapr client instance
        """
        self.secret_service = secret_service or SecretService(dapr_client=dapr_client)
        self.dapr_client = dapr_client or dapr_service_client
        self._fallback_cache: Dict[str, tuple[str, datetime]] = {}
        self._circuit_breaker_states: Dict[str, Dict[str, Any]] = {}
        self._fallback_usage_stats: Dict[str, int] = {}

    async def get_secret_with_fallback(
        self,
        store_name: str,
        key: str,
        fallback_config: FallbackConfig,
        alternative_store: Optional[str] = None
    ) -> Optional[str]:
        """Retrieve a secret with fallback mechanisms.

        Args:
            store_name: Name of the primary secret store
            key: Key of the secret to retrieve
            fallback_config: Configuration for fallback behavior
            alternative_store: Optional alternative store name

        Returns:
            Secret value or fallback value based on strategy

        Raises:
            HTTPException: If all retrieval methods fail and strategy is ERROR
        """
        # Check circuit breaker state
        if self._is_circuit_open(key):
            fallback_value = await self._get_cached_fallback(key)
            if fallback_value:
                await self._record_fallback_usage(key, "circuit_breaker")
                logger.warning(f"Circuit breaker open for {key}, returning cached value")
                return fallback_value

        try:
            # Primary retrieval from Dapr
            secret_value = await self.secret_service.get_secret(store_name, key)

            if secret_value is not None:
                # Reset circuit breaker on success
                self._reset_circuit_breaker(key)
                return secret_value

            # Primary retrieval failed, try fallback
            logger.warning(f"Primary secret retrieval failed for {key}, trying fallback")
            return await self._apply_fallback(key, fallback_config, alternative_store)

        except Exception as e:
            logger.error(f"Error retrieving secret {key} from primary store: {e}")

            # Apply fallback strategy
            fallback_value = await self._apply_fallback(key, fallback_config, alternative_store)

            if fallback_value is None and fallback_config.strategy == FallbackStrategy.ERROR:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Secret retrieval failed and no fallback available: {key}"
                )

            # Record fallback usage
            await self._record_fallback_usage(key, fallback_config.strategy.value)

            # Open circuit breaker on repeated failures
            if self._should_open_circuit(key):
                self._open_circuit_breaker(key)

            return fallback_value

    async def get_database_credentials_with_fallback(
        self,
        fallback_config: FallbackConfig
    ) -> Dict[str, str]:
        """Get database credentials with fallback mechanisms.

        Args:
            fallback_config: Configuration for fallback behavior

        Returns:
            Dictionary containing database connection parameters
        """
        try:
            # Primary retrieval
            creds = await self.secret_service.get_database_credentials()
            if creds:
                self._reset_circuit_breaker("database_credentials")
                return creds
        except Exception as e:
            logger.error(f"Error retrieving database credentials: {e}")

        # Fallback to environment variables
        if fallback_config.strategy == FallbackStrategy.ENVIRONMENT_VARIABLE:
            env_vars = [
                "DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME",
                "DB_USERNAME", "DB_PASSWORD"
            ]
            env_creds = {}

            for var in env_vars:
                value = os.getenv(var)
                if value:
                    env_creds[var.lower()] = value

            # Construct connection string if individual components exist
            if all(comp in env_creds for comp in ["db_host", "db_username", "db_password", "db_name"]):
                host = env_creds.get("db_host", "localhost")
                port = env_creds.get("db_port", "5432")
                username = env_creds["db_username"]
                password = env_creds["db_password"]
                db_name = env_creds["db_name"]

                connection_url = f"postgresql://{username}:{password}@{host}:{port}/{db_name}"
                env_creds["connection_string"] = connection_url

            # Use DATABASE_URL if available
            if "database_url" in env_creds:
                env_creds["connection_string"] = env_creds["database_url"]

            if "connection_string" in env_creds:
                await self._record_fallback_usage("database_credentials", "env_var")
                return {"connection_string": env_creds["connection_string"]}

        # Fallback to default value if configured
        if fallback_config.fallback_value:
            await self._record_fallback_usage("database_credentials", "default_value")
            return {"connection_string": fallback_config.fallback_value}

        # No fallback available
        if fallback_config.strategy == FallbackStrategy.ERROR:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database credentials not available and no fallback configured"
            )

        return {}

    async def get_api_key_with_fallback(
        self,
        api_name: str,
        fallback_config: FallbackConfig
    ) -> Optional[str]:
        """Get API key with fallback mechanisms.

        Args:
            api_name: Name of the API
            fallback_config: Configuration for fallback behavior

        Returns:
            API key value or fallback value
        """
        try:
            # Primary retrieval
            api_key = await self.secret_service.get_api_key(api_name)
            if api_key:
                self._reset_circuit_breaker(f"api_key_{api_name}")
                return api_key
        except Exception as e:
            logger.error(f"Error retrieving API key for {api_name}: {e}")

        # Apply fallback strategy
        fallback_key = f"api_key_{api_name}"
        fallback_value = await self._apply_fallback(fallback_key, fallback_config)

        if fallback_value:
            await self._record_fallback_usage(fallback_key, fallback_config.strategy.value)

        return fallback_value

    async def _apply_fallback(
        self,
        key: str,
        fallback_config: FallbackConfig,
        alternative_store: Optional[str] = None
    ) -> Optional[str]:
        """Apply the configured fallback strategy.

        Args:
            key: Key of the secret
            fallback_config: Configuration for fallback behavior
            alternative_store: Optional alternative store name

        Returns:
            Fallback value or None
        """
        strategy = fallback_config.strategy

        if strategy == FallbackStrategy.ENVIRONMENT_VARIABLE:
            # Try to get from environment variable
            env_key = key.upper().replace("-", "_").replace(" ", "_")
            env_value = os.getenv(env_key)
            if env_value:
                logger.info(f"Using environment variable fallback for {key}")
                await self._cache_fallback_value(key, env_value, fallback_config.cache_duration)
                return env_value

        elif strategy == FallbackStrategy.DEFAULT_VALUE:
            # Use the configured default value
            if fallback_config.fallback_value:
                logger.info(f"Using default value fallback for {key}")
                await self._cache_fallback_value(key, fallback_config.fallback_value, fallback_config.cache_duration)
                return fallback_config.fallback_value

        elif strategy == FallbackStrategy.CACHED_VALUE:
            # Try to get from cache
            cached_value = await self._get_cached_fallback(key)
            if cached_value:
                logger.info(f"Using cached fallback for {key}")
                return cached_value

        elif strategy == FallbackStrategy.ALTERNATIVE_STORE and alternative_store:
            # Try alternative store
            try:
                alt_value = await self.dapr_client.get_secret(
                    store_name=alternative_store,
                    key=key
                )
                if alt_value:
                    logger.info(f"Using alternative store fallback for {key}")
                    await self._cache_fallback_value(key, alt_value, fallback_config.cache_duration)
                    return alt_value
            except Exception as e:
                logger.warning(f"Alternative store fallback failed for {key}: {e}")

        elif strategy == FallbackStrategy.ERROR:
            # No fallback, raise error
            logger.error(f"No fallback available for {key}")
            return None

        return fallback_config.fallback_value

    async def _cache_fallback_value(self, key: str, value: str, duration: int) -> None:
        """Cache a fallback value.

        Args:
            key: Key to cache
            value: Value to cache
            duration: Duration in seconds
        """
        expiry = datetime.utcnow() + timedelta(seconds=duration)
        self._fallback_cache[key] = (value, expiry)
        logger.debug(f"Cached fallback value for {key} (expires in {duration}s)")

    async def _get_cached_fallback(self, key: str) -> Optional[str]:
        """Get a cached fallback value.

        Args:
            key: Key to retrieve

        Returns:
            Cached value or None if expired/not found
        """
        if key in self._fallback_cache:
            value, expiry = self._fallback_cache[key]
            if datetime.utcnow() < expiry:
                return value
            else:
                # Remove expired entry
                del self._fallback_cache[key]

        return None

    def _is_circuit_open(self, key: str) -> bool:
        """Check if circuit breaker is open for a key.

        Args:
            key: Key to check

        Returns:
            True if circuit is open (breaker tripped)
        """
        circuit_state = self._circuit_breaker_states.get(key, {})
        opened_at = circuit_state.get("opened_at")
        if not opened_at:
            return False

        # Circuit opens for 60 seconds by default
        open_duration = circuit_state.get("duration", 60)
        return (datetime.utcnow() - opened_at).seconds < open_duration

    def _open_circuit_breaker(self, key: str) -> None:
        """Open circuit breaker for a key.

        Args:
            key: Key to open circuit for
        """
        self._circuit_breaker_states[key] = {
            "opened_at": datetime.utcnow(),
            "duration": 60,  # Open for 60 seconds
            "failure_count": self._circuit_breaker_states.get(key, {}).get("failure_count", 0) + 1
        }
        logger.warning(f"Circuit breaker opened for {key}")

    def _reset_circuit_breaker(self, key: str) -> None:
        """Reset circuit breaker for a key.

        Args:
            key: Key to reset circuit for
        """
        if key in self._circuit_breaker_states:
            del self._circuit_breaker_states[key]
        logger.debug(f"Circuit breaker reset for {key}")

    def _should_open_circuit(self, key: str) -> bool:
        """Check if circuit breaker should be opened for a key.

        Args:
            key: Key to check

        Returns:
            True if circuit should be opened
        """
        circuit_state = self._circuit_breaker_states.get(key, {})
        failure_count = circuit_state.get("failure_count", 0)

        # Open circuit after 3 consecutive failures
        return failure_count >= 2

    async def _record_fallback_usage(self, key: str, strategy_used: str) -> None:
        """Record fallback usage statistics.

        Args:
            key: Key that used fallback
            strategy_used: Strategy that was used
        """
        stat_key = f"{key}_{strategy_used}"
        self._fallback_usage_stats[stat_key] = self._fallback_usage_stats.get(stat_key, 0) + 1

        logger.info(f"Fallback used for {key} with strategy {strategy_used}")

    def get_fallback_statistics(self) -> Dict[str, Any]:
        """Get fallback usage statistics.

        Returns:
            Dictionary with fallback usage statistics
        """
        return {
            "usage_stats": self._fallback_usage_stats.copy(),
            "circuit_states": {
                key: {
                    "opened": self._is_circuit_open(key),
                    "failure_count": self._circuit_breaker_states.get(key, {}).get("failure_count", 0)
                }
                for key in self._circuit_breaker_states.keys()
            },
            "cache_size": len(self._fallback_cache),
            "timestamp": datetime.utcnow().isoformat()
        }

    async def clear_cache(self) -> None:
        """Clear the fallback cache."""
        self._fallback_cache.clear()
        logger.info("Fallback cache cleared")


# Global instance for dependency injection
secret_fallback_service = SecretFallbackService()
