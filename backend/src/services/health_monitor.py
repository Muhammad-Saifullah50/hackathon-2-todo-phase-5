"""Health monitoring service using Dapr health checks.

This module provides service health monitoring, health aggregation,
and integration with Dapr's health check system for resilient service communication.
"""

import asyncio
import logging
from typing import Dict, List, Optional, Any, Callable
from datetime import datetime, timedelta
from enum import Enum
from dataclasses import dataclass
import time
import json

from fastapi import HTTPException, status
from pydantic import BaseModel

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class HealthStatus(Enum):
    """Health status of a service."""

    HEALTHY = "healthy"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"
    DEGRADED = "degraded"


@dataclass
class HealthCheckResult:
    """Result of a health check."""

    service_name: str
    status: HealthStatus
    timestamp: datetime
    response_time: float
    details: Optional[Dict[str, Any]] = None
    message: Optional[str] = None


@dataclass
class ServiceHealth:
    """Overall health information for a service."""

    service_name: str
    status: HealthStatus
    last_check: datetime
    response_time: float
    checks_performed: int
    failures: int
    uptime_percentage: float
    details: Optional[Dict[str, Any]] = None


class HealthCheckConfig(BaseModel):
    """Configuration for health checks."""

    interval: int = 30  # seconds
    timeout: float = 10.0  # seconds
    failure_threshold: int = 3
    success_threshold: int = 2
    enabled: bool = True


class HealthMonitorService:
    """Service for monitoring service health and health aggregation."""

    def __init__(self):
        self._service_configs: Dict[str, HealthCheckConfig] = {}
        self._service_health: Dict[str, ServiceHealth] = {}
        self._health_results: Dict[str, List[HealthCheckResult]] = {}
        self._running_monitors: Dict[str, asyncio.Task] = {}
        self._check_functions: Dict[str, Callable] = {}

    def register_health_check(
        self,
        service_name: str,
        check_function: Callable,
        config: Optional[HealthCheckConfig] = None
    ):
        """Register a health check function for a service.

        Args:
            service_name: Name of the service
            check_function: Async function that performs health check
            config: Health check configuration
        """
        if config is None:
            config = HealthCheckConfig()

        self._service_configs[service_name] = config
        self._check_functions[service_name] = check_function

        # Initialize service health
        self._service_health[service_name] = ServiceHealth(
            service_name=service_name,
            status=HealthStatus.UNKNOWN,
            last_check=datetime.utcnow(),
            response_time=0.0,
            checks_performed=0,
            failures=0,
            uptime_percentage=0.0
        )
        self._health_results[service_name] = []

        logger.info(f"Registered health check for {service_name}")

    async def run_single_health_check(self, service_name: str) -> HealthCheckResult:
        """Run a single health check for a service.

        Args:
            service_name: Name of the service to check

        Returns:
            Health check result
        """
        if service_name not in self._check_functions:
            raise ValueError(f"No health check registered for {service_name}")

        start_time = time.time()
        timestamp = datetime.utcnow()

        try:
            # Execute the health check function
            check_result = await self._check_functions[service_name]()

            response_time = time.time() - start_time

            # Determine status based on check result
            if isinstance(check_result, dict):
                status_val = check_result.get('status', HealthStatus.HEALTHY.value)
                details = check_result.get('details', {})
                message = check_result.get('message', '')

                health_status = HealthStatus(status_val.lower())
            else:
                # Assume boolean or truthy result
                health_status = HealthStatus.HEALTHY if check_result else HealthStatus.UNHEALTHY
                details = {}
                message = '' if check_result else 'Health check failed'

            result = HealthCheckResult(
                service_name=service_name,
                status=health_status,
                timestamp=timestamp,
                response_time=response_time,
                details=details,
                message=message
            )

            # Update service health
            await self._update_service_health(service_name, result)

            logger.debug(f"Health check for {service_name}: {health_status.value} ({response_time:.3f}s)")
            return result

        except Exception as e:
            response_time = time.time() - start_time

            result = HealthCheckResult(
                service_name=service_name,
                status=HealthStatus.UNHEALTHY,
                timestamp=timestamp,
                response_time=response_time,
                message=str(e)
            )

            await self._update_service_health(service_name, result)

            logger.warning(f"Health check failed for {service_name}: {str(e)}")
            return result

    async def _update_service_health(self, service_name: str, result: HealthCheckResult):
        """Update service health based on check result.

        Args:
            service_name: Name of the service
            result: Health check result
        """
        if service_name not in self._service_health:
            return

        service_health = self._service_health[service_name]

        # Update health history
        if service_name not in self._health_results:
            self._health_results[service_name] = []

        self._health_results[service_name].append(result)

        # Keep only recent results (last 100)
        if len(self._health_results[service_name]) > 100:
            self._health_results[service_name] = self._health_results[service_name][-100:]

        # Update statistics
        service_health.last_check = result.timestamp
        service_health.response_time = result.response_time

        if result.status == HealthStatus.UNHEALTHY:
            service_health.failures += 1

        service_health.checks_performed += 1

        # Calculate uptime percentage
        if service_health.checks_performed > 0:
            service_health.uptime_percentage = (
                (service_health.checks_performed - service_health.failures) /
                service_health.checks_performed * 100
            )

        # Determine overall status based on recent results
        recent_results = self._health_results[service_name][-5:]  # last 5 checks
        unhealthy_count = sum(1 for r in recent_results if r.status == HealthStatus.UNHEALTHY)

        if unhealthy_count >= 3:  # 3 out of last 5
            service_health.status = HealthStatus.UNHEALTHY
        elif unhealthy_count >= 1:  # 1 out of last 5
            service_health.status = HealthStatus.DEGRADED
        else:
            service_health.status = HealthStatus.HEALTHY

        service_health.details = result.details

    async def get_service_health(self, service_name: str) -> Optional[ServiceHealth]:
        """Get health information for a specific service.

        Args:
            service_name: Name of the service

        Returns:
            Service health information or None if not found
        """
        return self._service_health.get(service_name)

    def get_all_service_health(self) -> Dict[str, ServiceHealth]:
        """Get health information for all services.

        Returns:
            Dictionary mapping service names to health information
        """
        return self._service_health.copy()

    async def get_health_summary(self) -> Dict[str, Any]:
        """Get a summary of all service health.

        Returns:
            Health summary with counts and percentages
        """
        all_health = self.get_all_service_health()

        total_services = len(all_health)
        healthy_count = sum(1 for h in all_health.values() if h.status == HealthStatus.HEALTHY)
        unhealthy_count = sum(1 for h in all_health.values() if h.status == HealthStatus.UNHEALTHY)
        degraded_count = sum(1 for h in all_health.values() if h.status == HealthStatus.DEGRADED)
        unknown_count = sum(1 for h in all_health.values() if h.status == HealthStatus.UNKNOWN)

        # Calculate average response time
        total_response_time = sum(h.response_time for h in all_health.values())
        avg_response_time = total_response_time / total_services if total_services > 0 else 0.0

        return {
            "total_services": total_services,
            "healthy_services": healthy_count,
            "unhealthy_services": unhealthy_count,
            "degraded_services": degraded_count,
            "unknown_services": unknown_count,
            "healthy_percentage": (healthy_count / total_services * 100) if total_services > 0 else 0,
            "average_response_time": avg_response_time,
            "timestamp": datetime.utcnow().isoformat()
        }

    def start_continuous_monitoring(self, service_name: str):
        """Start continuous monitoring for a service.

        Args:
            service_name: Name of the service to monitor
        """
        if service_name not in self._service_configs:
            raise ValueError(f"No health check configured for {service_name}")

        config = self._service_configs[service_name]

        if not config.enabled:
            logger.info(f"Health monitoring disabled for {service_name}")
            return

        if service_name in self._running_monitors:
            logger.warning(f"Health monitoring already running for {service_name}")
            return

        async def monitor_loop():
            while service_name in self._running_monitors:  # Check if still running
                try:
                    await self.run_single_health_check(service_name)

                    # Sleep for configured interval
                    await asyncio.sleep(config.interval)

                except asyncio.CancelledError:
                    logger.info(f"Health monitoring cancelled for {service_name}")
                    break
                except Exception as e:
                    logger.error(f"Error in health monitoring loop for {service_name}: {e}")
                    await asyncio.sleep(config.interval)  # Continue despite error

        # Create and store the monitoring task
        task = asyncio.create_task(monitor_loop())
        self._running_monitors[service_name] = task

        logger.info(f"Started continuous health monitoring for {service_name}")

    def stop_continuous_monitoring(self, service_name: str):
        """Stop continuous monitoring for a service.

        Args:
            service_name: Name of the service to stop monitoring
        """
        if service_name in self._running_monitors:
            task = self._running_monitors[service_name]
            task.cancel()
            del self._running_monitors[service_name]
            logger.info(f"Stopped health monitoring for {service_name}")

    def stop_all_monitoring(self):
        """Stop all continuous monitoring."""
        for service_name in list(self._running_monitors.keys()):
            self.stop_continuous_monitoring(service_name)

    async def check_dapr_service_health(self, app_id: str) -> HealthCheckResult:
        """Check the health of a Dapr service.

        Args:
            app_id: Dapr application ID

        Returns:
            Health check result
        """
        start_time = time.time()
        timestamp = datetime.utcnow()

        try:
            # Try to invoke a simple health check endpoint
            result = await dapr_service_client.invoke_service(
                app_id=app_id,
                method="health",
                data={}
            )

            response_time = time.time() - start_time

            # Check if the response indicates health
            if isinstance(result, dict) and result.get('status') in ['healthy', 'ready', 'ok']:
                status = HealthStatus.HEALTHY
            else:
                status = HealthStatus.DEGRADED

            return HealthCheckResult(
                service_name=app_id,
                status=status,
                timestamp=timestamp,
                response_time=response_time,
                details=result
            )

        except HTTPException as e:
            response_time = time.time() - start_time

            return HealthCheckResult(
                service_name=app_id,
                status=HealthStatus.UNHEALTHY,
                timestamp=timestamp,
                response_time=response_time,
                message=f"HTTP error: {e.status_code} - {e.detail}"
            )

        except Exception as e:
            response_time = time.time() - start_time

            return HealthCheckResult(
                service_name=app_id,
                status=HealthStatus.UNHEALTHY,
                timestamp=timestamp,
                response_time=response_time,
                message=f"Error: {str(e)}"
            )

    async def aggregate_health(self, service_names: List[str]) -> Dict[str, Any]:
        """Aggregate health information for multiple services.

        Args:
            service_names: List of service names to aggregate

        Returns:
            Aggregated health information
        """
        results = {}
        for service_name in service_names:
            health = await self.get_service_health(service_name)
            if health:
                results[service_name] = {
                    "status": health.status.value,
                    "response_time": health.response_time,
                    "uptime_percentage": health.uptime_percentage,
                    "checks_performed": health.checks_performed,
                    "failures": health.failures
                }

        # Calculate overall health
        total_services = len(results)
        healthy_count = sum(1 for h in results.values() if h["status"] == "healthy")

        overall_status = "healthy" if healthy_count == total_services else (
            "degraded" if healthy_count > total_services / 2 else "unhealthy"
        )

        return {
            "overall_status": overall_status,
            "services": results,
            "summary": {
                "total": total_services,
                "healthy": healthy_count,
                "unhealthy": total_services - healthy_count,
                "timestamp": datetime.utcnow().isoformat()
            }
        }


# Global instance for dependency injection
health_monitor_service = HealthMonitorService()
