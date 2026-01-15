"""Job status tracking and monitoring service for scheduled reminders.

This module provides comprehensive monitoring and tracking for scheduled job execution,
including status updates, performance metrics, and alerting capabilities.
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional, Callable
from datetime import datetime, timedelta
from enum import Enum
from dataclasses import dataclass
import time

from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class JobStatus(Enum):
    """Status of a scheduled job."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    RETRYING = "retrying"


class JobPriority(Enum):
    """Priority levels for jobs."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass
class JobMetrics:
    """Performance metrics for job execution."""

    total_jobs: int = 0
    completed_jobs: int = 0
    failed_jobs: int = 0
    average_execution_time: float = 0.0
    success_rate: float = 0.0
    throughput_per_minute: float = 0.0


@dataclass
class JobHistory:
    """Historical record of job execution."""

    job_id: str
    execution_time: datetime
    status: JobStatus
    execution_duration: float
    error_message: Optional[str] = None
    retry_count: int = 0


class JobMonitoringConfig:
    """Configuration for job monitoring service."""

    def __init__(
        self,
        retention_days: int = 30,
        history_limit: int = 1000,
        alert_threshold_failure_rate: float = 0.1,  # 10% failure rate
        alert_threshold_slow_execution: float = 30.0,  # 30 seconds
        metrics_refresh_interval: int = 60,  # seconds
        enable_alerts: bool = True
    ):
        self.retention_days = retention_days
        self.history_limit = history_limit
        self.alert_threshold_failure_rate = alert_threshold_failure_rate
        self.alert_threshold_slow_execution = alert_threshold_slow_execution
        self.metrics_refresh_interval = metrics_refresh_interval
        self.enable_alerts = enable_alerts


class JobMonitoringService:
    """Service for monitoring and tracking scheduled job execution."""

    def __init__(self, config: Optional[JobMonitoringConfig] = None, dapr_client=None):
        self.config = config or JobMonitoringConfig()
        self.dapr_client = dapr_client or dapr_service_client
        self._metrics = JobMetrics()
        self._running = False
        self._monitoring_task: Optional[asyncio.Task] = None
        self._alert_callbacks: List[Callable] = []
        self._performance_history: List[Dict[str, Any]] = []

    async def start_monitoring(self):
        """Start the monitoring service."""
        if self._running:
            logger.warning("Job monitoring is already running")
            return

        self._running = True
        self._monitoring_task = asyncio.create_task(self._monitoring_loop())
        logger.info("Job monitoring started")

    async def stop_monitoring(self):
        """Stop the monitoring service."""
        if not self._running:
            logger.warning("Job monitoring is not running")
            return

        self._running = False
        if self._monitoring_task:
            self._monitoring_task.cancel()
            try:
                await self._monitoring_task
            except asyncio.CancelledError:
                pass

        logger.info("Job monitoring stopped")

    async def _monitoring_loop(self):
        """Main monitoring loop."""
        while self._running:
            try:
                # Update metrics periodically
                await self._update_metrics()

                # Check for alerts
                await self._check_alert_conditions()

                # Clean up old records
                await self._cleanup_old_records()

                await asyncio.sleep(self.config.metrics_refresh_interval)

            except asyncio.CancelledError:
                logger.info("Job monitoring loop cancelled")
                break
            except Exception as e:
                logger.error(f"Error in monitoring loop: {e}")
                await asyncio.sleep(self.config.metrics_refresh_interval)

    async def _update_metrics(self):
        """Update performance metrics."""
        try:
            # Get job statistics from state store
            stats = await self._get_job_statistics()

            self._metrics.total_jobs = stats.get("total", 0)
            self._metrics.completed_jobs = stats.get("completed", 0)
            self._metrics.failed_jobs = stats.get("failed", 0)

            if self._metrics.total_jobs > 0:
                self._metrics.success_rate = self._metrics.completed_jobs / self._metrics.total_jobs

                # Calculate average execution time from recent history
                recent_executions = await self._get_recent_executions()
                if recent_executions:
                    total_time = sum(ex.get("execution_duration", 0) for ex in recent_executions)
                    count = len(recent_executions)
                    self._metrics.average_execution_time = total_time / count if count > 0 else 0.0

        except Exception as e:
            logger.error(f"Error updating metrics: {e}")

    async def _get_job_statistics(self) -> Dict[str, int]:
        """Get job statistics from state store."""
        try:
            # In a real implementation, we'd query the state store for job statistics
            # For now, we'll simulate by scanning job records
            index_key = "scheduled-jobs-index"
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            stats = {"total": 0, "completed": 0, "failed": 0, "running": 0, "pending": 0}

            if index_data:
                job_ids = index_data.get("job_ids", [])
                for job_id in job_ids[-100:]:  # Check last 100 jobs to avoid performance issues
                    job_data = await self.dapr_client.get_state(
                        store_name="postgres-statestore",
                        key=f"scheduled-job-{job_id}"
                    )

                    if job_data:
                        stats["total"] += 1
                        status = job_data.get("status", "unknown")
                        if status in ["completed", "COMPLETED"]:
                            stats["completed"] += 1
                        elif status in ["failed", "FAILED"]:
                            stats["failed"] += 1
                        elif status in ["running", "RUNNING"]:
                            stats["running"] += 1
                        elif status in ["pending", "PENDING"]:
                            stats["pending"] += 1

            return stats

        except Exception as e:
            logger.error(f"Error getting job statistics: {e}")
            return {"total": 0, "completed": 0, "failed": 0, "running": 0, "pending": 0}

    async def _get_recent_executions(self) -> List[Dict[str, Any]]:
        """Get recent job execution records."""
        try:
            history_key = "job-execution-history"
            history_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=history_key
            )

            if history_data:
                return history_data.get("recent_executions", [])[-50:]  # Last 50 executions

            return []

        except Exception as e:
            logger.error(f"Error getting recent executions: {e}")
            return []

    async def _check_alert_conditions(self):
        """Check if any alert conditions are met."""
        if not self.config.enable_alerts:
            return

        try:
            # Check failure rate
            if self._metrics.total_jobs > 10:  # Minimum threshold
                failure_rate = self._metrics.failed_jobs / self._metrics.total_jobs
                if failure_rate > self.config.alert_threshold_failure_rate:
                    await self._trigger_alert(
                        "HIGH_FAILURE_RATE",
                        f"Failure rate {failure_rate:.2%} exceeds threshold {self.config.alert_threshold_failure_rate:.2%}",
                        {"failure_rate": failure_rate, "threshold": self.config.alert_threshold_failure_rate}
                    )

            # Check for slow execution
            if self._metrics.average_execution_time > self.config.alert_threshold_slow_execution:
                await self._trigger_alert(
                    "SLOW_EXECUTION",
                    f"Average execution time {self._metrics.average_execution_time:.2f}s exceeds threshold {self.config.alert_threshold_slow_execution}s",
                    {"avg_execution_time": self._metrics.average_execution_time, "threshold": self.config.alert_threshold_slow_execution}
                )

        except Exception as e:
            logger.error(f"Error checking alert conditions: {e}")

    async def _trigger_alert(self, alert_type: str, message: str, details: Dict[str, Any]):
        """Trigger an alert."""
        alert_data = {
            "timestamp": datetime.utcnow().isoformat(),
            "alert_type": alert_type,
            "message": message,
            "details": details
        }

        logger.warning(f"ALERT: {message}")

        # Execute registered callbacks
        for callback in self._alert_callbacks:
            try:
                await callback(alert_data)
            except Exception as e:
                logger.error(f"Error in alert callback: {e}")

    def register_alert_callback(self, callback: Callable):
        """Register a callback function for alerts."""
        self._alert_callbacks.append(callback)

    def unregister_alert_callback(self, callback: Callable):
        """Unregister a callback function for alerts."""
        if callback in self._alert_callbacks:
            self._alert_callbacks.remove(callback)

    async def record_job_start(self, job_id: str, job_details: Optional[Dict[str, Any]] = None):
        """Record when a job starts execution."""
        try:
            # Update job status in state store
            job_key = f"scheduled-job-{job_id}"
            job_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=job_key
            )

            if job_data:
                job_data["status"] = JobStatus.RUNNING.value
                job_data["started_at"] = datetime.utcnow().isoformat()

                await self.dapr_client.save_state(
                    store_name="postgres-statestore",
                    key=job_key,
                    value=job_data
                )

            # Add to execution history
            execution_record = {
                "job_id": job_id,
                "started_at": datetime.utcnow().isoformat(),
                "status": JobStatus.RUNNING.value,
                "job_details": job_details or {}
            }

            await self._add_execution_record(execution_record)

        except Exception as e:
            logger.error(f"Error recording job start for {job_id}: {e}")

    async def record_job_completion(
        self,
        job_id: str,
        status: JobStatus,
        execution_duration: float,
        error_message: Optional[str] = None,
        retry_count: int = 0
    ):
        """Record when a job completes execution."""
        try:
            # Update job status in state store
            job_key = f"scheduled-job-{job_id}"
            job_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=job_key
            )

            if job_data:
                job_data["status"] = status.value
                job_data["completed_at"] = datetime.utcnow().isoformat()
                job_data["execution_duration"] = execution_duration
                job_data["error_message"] = error_message
                job_data["retry_count"] = retry_count

                await self.dapr_client.save_state(
                    store_name="postgres-statestore",
                    key=job_key,
                    value=job_data
                )

            # Add to execution history
            execution_record = {
                "job_id": job_id,
                "completed_at": datetime.utcnow().isoformat(),
                "status": status.value,
                "execution_duration": execution_duration,
                "error_message": error_message,
                "retry_count": retry_count
            }

            await self._add_execution_record(execution_record)

            # Update metrics
            if status == JobStatus.COMPLETED:
                self._metrics.completed_jobs += 1
            elif status in [JobStatus.FAILED, JobStatus.TIMEOUT]:
                self._metrics.failed_jobs += 1

            # Add to performance history
            perf_record = {
                "job_id": job_id,
                "timestamp": datetime.utcnow(),
                "duration": execution_duration,
                "status": status.value
            }
            self._performance_history.append(perf_record)

            # Keep history size manageable
            if len(self._performance_history) > 1000:
                self._performance_history = self._performance_history[-500:]

        except Exception as e:
            logger.error(f"Error recording job completion for {job_id}: {e}")

    async def _add_execution_record(self, record: Dict[str, Any]):
        """Add an execution record to history."""
        try:
            history_key = "job-execution-history"
            history_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=history_key
            )

            if not history_data:
                history_data = {"recent_executions": []}

            # Add new record
            history_data["recent_executions"].append(record)

            # Limit history size
            if len(history_data["recent_executions"]) > self.config.history_limit:
                history_data["recent_executions"] = history_data["recent_executions"][-self.config.history_limit:]

            await self.dapr_client.save_state(
                store_name="postgres-statestore",
                key=history_key,
                value=history_data
            )

        except Exception as e:
            logger.error(f"Error adding execution record: {e}")

    async def get_job_status(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Get the status of a specific job."""
        try:
            job_key = f"scheduled-job-{job_id}"
            job_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=job_key
            )

            if not job_data:
                return None

            return {
                "job_id": job_id,
                "status": job_data.get("status"),
                "created_at": job_data.get("created_at"),
                "scheduled_time": job_data.get("scheduled_time"),
                "started_at": job_data.get("started_at"),
                "completed_at": job_data.get("completed_at"),
                "execution_duration": job_data.get("execution_duration"),
                "error_message": job_data.get("error_message"),
                "retry_count": job_data.get("retry_count"),
                "task_id": job_data.get("task_id"),
                "user_id": job_data.get("user_id")
            }

        except Exception as e:
            logger.error(f"Error getting job status for {job_id}: {e}")
            return None

    async def get_job_history(self, job_id: str, limit: int = 10) -> List[JobHistory]:
        """Get execution history for a specific job."""
        try:
            # Look for job history in execution records
            history_key = "job-execution-history"
            history_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=history_key
            )

            if not history_data:
                return []

            job_executions = [
                record for record in history_data.get("recent_executions", [])
                if record.get("job_id") == job_id
            ][-limit:]  # Get last 'limit' executions

            job_history = []
            for record in job_executions:
                job_history.append(JobHistory(
                    job_id=record["job_id"],
                    execution_time=datetime.fromisoformat(record["completed_at"]),
                    status=JobStatus(record["status"]),
                    execution_duration=record.get("execution_duration", 0.0),
                    error_message=record.get("error_message"),
                    retry_count=record.get("retry_count", 0)
                ))

            return job_history

        except Exception as e:
            logger.error(f"Error getting job history for {job_id}: {e}")
            return []

    async def get_jobs_by_status(self, status: JobStatus, limit: int = 100) -> List[Dict[str, Any]]:
        """Get all jobs with a specific status."""
        try:
            index_key = "scheduled-jobs-index"
            index_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=index_key
            )

            if not index_data:
                return []

            job_ids = index_data.get("job_ids", [])
            matching_jobs = []

            for job_id in job_ids[-limit:]:  # Check last 'limit' jobs
                job_data = await self.dapr_client.get_state(
                    store_name="postgres-statestore",
                    key=f"scheduled-job-{job_id}"
                )

                if job_data and job_data.get("status") == status.value:
                    matching_jobs.append({
                        "job_id": job_id,
                        "status": job_data.get("status"),
                        "task_id": job_data.get("task_id"),
                        "user_id": job_data.get("user_id"),
                        "scheduled_time": job_data.get("scheduled_time"),
                        "created_at": job_data.get("created_at")
                    })

            return matching_jobs

        except Exception as e:
            logger.error(f"Error getting jobs with status {status.value}: {e}")
            return []

    async def get_performance_metrics(self) -> JobMetrics:
        """Get current performance metrics."""
        return self._metrics

    async def get_performance_trends(self, hours: int = 24) -> Dict[str, Any]:
        """Get performance trends over time."""
        try:
            cutoff_time = datetime.utcnow() - timedelta(hours=hours)

            recent_perf = [
                perf for perf in self._performance_history
                if perf["timestamp"] >= cutoff_time
            ]

            if not recent_perf:
                return {
                    "period_hours": hours,
                    "total_executions": 0,
                    "average_duration": 0.0,
                    "success_rate": 0.0,
                    "trend_data": []
                }

            # Calculate metrics
            total_duration = sum(p["duration"] for p in recent_perf)
            total_count = len(recent_perf)
            successful_count = sum(1 for p in recent_perf if p["status"] == JobStatus.COMPLETED.value)

            # Group by hour for trend analysis
            hourly_data = {}
            for perf in recent_perf:
                hour_key = perf["timestamp"].strftime("%Y-%m-%d %H:00")
                if hour_key not in hourly_data:
                    hourly_data[hour_key] = {"executions": 0, "duration_sum": 0.0, "successes": 0}

                hourly_data[hour_key]["executions"] += 1
                hourly_data[hour_key]["duration_sum"] += perf["duration"]
                if perf["status"] == JobStatus.COMPLETED.value:
                    hourly_data[hour_key]["successes"] += 1

            trend_data = []
            for hour, data in hourly_data.items():
                avg_duration = data["duration_sum"] / data["executions"] if data["executions"] > 0 else 0
                success_rate = data["successes"] / data["executions"] if data["executions"] > 0 else 0
                trend_data.append({
                    "hour": hour,
                    "executions": data["executions"],
                    "average_duration": avg_duration,
                    "success_rate": success_rate
                })

            return {
                "period_hours": hours,
                "total_executions": total_count,
                "average_duration": total_duration / total_count if total_count > 0 else 0.0,
                "success_rate": successful_count / total_count if total_count > 0 else 0.0,
                "trend_data": sorted(trend_data, key=lambda x: x["hour"])
            }

        except Exception as e:
            logger.error(f"Error getting performance trends: {e}")
            return {
                "period_hours": hours,
                "total_executions": 0,
                "average_duration": 0.0,
                "success_rate": 0.0,
                "trend_data": []
            }

    async def _cleanup_old_records(self):
        """Clean up old execution records to manage storage."""
        try:
            cutoff_date = datetime.utcnow() - timedelta(days=self.config.retention_days)

            # Clean up execution history
            history_key = "job-execution-history"
            history_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=history_key
            )

            if history_data:
                recent_executions = []
                for record in history_data.get("recent_executions", []):
                    record_time = datetime.fromisoformat(record["completed_at"])
                    if record_time >= cutoff_date:
                        recent_executions.append(record)

                history_data["recent_executions"] = recent_executions
                await self.dapr_client.save_state(
                    store_name="postgres-statestore",
                    key=history_key,
                    value=history_data
                )

            # Clean up performance history
            self._performance_history = [
                perf for perf in self._performance_history
                if perf["timestamp"] >= cutoff_date
            ]

        except Exception as e:
            logger.error(f"Error cleaning up old records: {e}")

    def get_alert_configuration(self) -> Dict[str, Any]:
        """Get current alert configuration."""
        return {
            "retention_days": self.config.retention_days,
            "history_limit": self.config.history_limit,
            "alert_threshold_failure_rate": self.config.alert_threshold_failure_rate,
            "alert_threshold_slow_execution": self.config.alert_threshold_slow_execution,
            "metrics_refresh_interval": self.config.metrics_refresh_interval,
            "enable_alerts": self.config.enable_alerts
        }

    def update_alert_configuration(self, **kwargs):
        """Update alert configuration."""
        for key, value in kwargs.items():
            if hasattr(self.config, key):
                setattr(self.config, key, value)

    async def get_job_queue_status(self) -> Dict[str, int]:
        """Get status of the job execution queue."""
        # In a real implementation, this would check the actual job queue
        # For now, we'll provide a simulated status based on job statistics
        stats = await self._get_job_statistics()

        return {
            "pending_jobs": stats.get("pending", 0),
            "running_jobs": stats.get("running", 0),
            "queued_for_execution": stats.get("pending", 0),  # Simplified
            "ready_for_processing": max(0, stats.get("pending", 0) - stats.get("running", 0))
        }


# Global instance for dependency injection
job_monitoring_service = JobMonitoringService()
