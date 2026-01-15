"""Comprehensive logging service for service communication.

This module provides structured logging for service communication with
trace correlation, performance metrics, and audit trails for observability.
"""

import asyncio
import logging
from typing import Any, Dict, Optional, List
from datetime import datetime
from enum import Enum
from dataclasses import dataclass
import time
import json
import traceback
from uuid import uuid4

from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class LogLevel(Enum):
    """Log levels for service communication."""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class LogEventType(Enum):
    """Types of log events for service communication."""

    SERVICE_INVOCATION_START = "service_invocation_start"
    SERVICE_INVOCATION_SUCCESS = "service_invocation_success"
    SERVICE_INVOCATION_ERROR = "service_invocation_error"
    CIRCUIT_BREAKER_OPEN = "circuit_breaker_open"
    CIRCUIT_BREAKER_CLOSE = "circuit_breaker_close"
    RETRY_ATTEMPT = "retry_attempt"
    TIMEOUT_OCCURRED = "timeout_occurred"
    FALLBACK_USED = "fallback_used"
    BULKHEAD_REJECTION = "bulkhead_rejection"
    HEALTH_CHECK = "health_check"


@dataclass
class LogEntry:
    """Structured log entry for service communication."""

    trace_id: str
    span_id: str
    timestamp: datetime
    level: LogLevel
    event_type: LogEventType
    service_name: str
    method: str
    duration_ms: Optional[float] = None
    request_data: Optional[Dict[str, Any]] = None
    response_data: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None
    tags: Optional[Dict[str, str]] = None
    metadata: Optional[Dict[str, Any]] = None


class LoggingConfig:
    """Configuration for logging service."""

    def __init__(
        self,
        log_level: LogLevel = LogLevel.INFO,
        include_request_data: bool = False,
        include_response_data: bool = False,
        mask_sensitive_data: bool = True,
        sensitive_fields: Optional[List[str]] = None,
        max_message_size: int = 10000,  # 10KB
        enable_correlation: bool = True
    ):
        self.log_level = log_level
        self.include_request_data = include_request_data
        self.include_response_data = include_response_data
        self.mask_sensitive_data = mask_sensitive_data
        self.sensitive_fields = sensitive_fields or ["password", "token", "secret", "key", "auth"]
        self.max_message_size = max_message_size
        self.enable_correlation = enable_correlation


class LoggingService:
    """Service for structured logging of service communication."""

    def __init__(self, config: Optional[LoggingConfig] = None):
        self.config = config or LoggingConfig()
        self._logger = logging.getLogger("service_communication")
        self._log_buffer: List[LogEntry] = []
        self._buffer_size = 1000  # Keep last 1000 log entries

    def log_event(
        self,
        event_type: LogEventType,
        service_name: str,
        method: str,
        trace_id: Optional[str] = None,
        span_id: Optional[str] = None,
        duration_ms: Optional[float] = None,
        request_data: Optional[Dict[str, Any]] = None,
        response_data: Optional[Dict[str, Any]] = None,
        error_message: Optional[str] = None,
        tags: Optional[Dict[str, str]] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> LogEntry:
        """Log a service communication event.

        Args:
            event_type: Type of the event
            service_name: Name of the service involved
            method: Method that was called
            trace_id: Trace ID for correlation
            span_id: Span ID for correlation
            duration_ms: Duration of the operation in milliseconds
            request_data: Request payload (may be masked)
            response_data: Response payload (may be masked)
            error_message: Error message if applicable
            tags: Additional tags for filtering
            metadata: Additional metadata

        Returns:
            The created log entry
        """
        if trace_id is None and self.config.enable_correlation:
            trace_id = str(uuid4())

        if span_id is None:
            span_id = str(uuid4())

        # Determine log level based on event type
        level = self._get_log_level_for_event(event_type)

        # Prepare data with potential masking
        prepared_request_data = self._prepare_data(request_data)
        prepared_response_data = self._prepare_data(response_data)

        log_entry = LogEntry(
            trace_id=trace_id,
            span_id=span_id,
            timestamp=datetime.utcnow(),
            level=level,
            event_type=event_type,
            service_name=service_name,
            method=method,
            duration_ms=duration_ms,
            request_data=prepared_request_data,
            response_data=prepared_response_data,
            error_message=error_message,
            tags=tags,
            metadata=metadata
        )

        # Add to buffer
        self._add_to_buffer(log_entry)

        # Actually log the event
        self._emit_log(log_entry)

        return log_entry

    def _get_log_level_for_event(self, event_type: LogEventType) -> LogLevel:
        """Determine appropriate log level for an event type."""
        level_map = {
            LogEventType.SERVICE_INVOCATION_START: LogLevel.DEBUG,
            LogEventType.SERVICE_INVOCATION_SUCCESS: LogLevel.INFO,
            LogEventType.SERVICE_INVOCATION_ERROR: LogLevel.ERROR,
            LogEventType.CIRCUIT_BREAKER_OPEN: LogLevel.WARNING,
            LogEventType.CIRCUIT_BREAKER_CLOSE: LogLevel.INFO,
            LogEventType.RETRY_ATTEMPT: LogLevel.DEBUG,
            LogEventType.TIMEOUT_OCCURRED: LogLevel.WARNING,
            LogEventType.FALLBACK_USED: LogLevel.WARNING,
            LogEventType.BULKHEAD_REJECTION: LogLevel.WARNING,
            LogEventType.HEALTH_CHECK: LogLevel.DEBUG
        }
        return level_map.get(event_type, LogLevel.INFO)

    def _prepare_data(self, data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Prepare data for logging, potentially masking sensitive information."""
        if data is None:
            return None

        if not self.config.mask_sensitive_data:
            return self._truncate_data(data)

        # Deep copy and mask sensitive fields
        prepared = self._deep_copy_and_mask(data)
        return self._truncate_data(prepared)

    def _deep_copy_and_mask(self, obj: Any) -> Any:
        """Deep copy an object while masking sensitive fields."""
        if isinstance(obj, dict):
            result = {}
            for key, value in obj.items():
                if key.lower() in self.config.sensitive_fields:
                    result[key] = "***MASKED***"
                else:
                    result[key] = self._deep_copy_and_mask(value)
            return result
        elif isinstance(obj, list):
            return [self._deep_copy_and_mask(item) for item in obj]
        else:
            return obj

    def _truncate_data(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Truncate data if it exceeds maximum size."""
        serialized = json.dumps(data, default=str)
        if len(serialized) > self.config.max_message_size:
            # Truncate and add indication
            truncated = serialized[:self.config.max_message_size - 50] + "...[TRUNCATED]"
            try:
                return json.loads(truncated)
            except json.JSONDecodeError:
                return {"error": "Data too large to log", "size": len(serialized)}
        return data

    def _add_to_buffer(self, log_entry: LogEntry):
        """Add log entry to in-memory buffer."""
        self._log_buffer.append(log_entry)

        # Keep buffer size manageable
        if len(self._log_buffer) > self._buffer_size:
            self._log_buffer = self._log_buffer[-self._buffer_size:]

    def _emit_log(self, log_entry: LogEntry):
        """Actually emit the log entry to the configured logger."""
        message = self._format_log_message(log_entry)

        # Log at appropriate level
        if log_entry.level == LogLevel.DEBUG:
            self._logger.debug(message)
        elif log_entry.level == LogLevel.INFO:
            self._logger.info(message)
        elif log_entry.level == LogLevel.WARNING:
            self._logger.warning(message)
        elif log_entry.level == LogLevel.ERROR:
            self._logger.error(message)
        elif log_entry.level == LogLevel.CRITICAL:
            self._logger.critical(message)

    def _format_log_message(self, log_entry: LogEntry) -> str:
        """Format a log entry as a structured message."""
        parts = [
            f"TRACE_ID={log_entry.trace_id}",
            f"SPAN_ID={log_entry.span_id}",
            f"SERVICE={log_entry.service_name}",
            f"METHOD={log_entry.method}",
            f"EVENT={log_entry.event_type.value}"
        ]

        if log_entry.duration_ms is not None:
            parts.append(f"DURATION_MS={log_entry.duration_ms:.2f}")

        if log_entry.error_message:
            parts.append(f"ERROR='{log_entry.error_message}'")

        return " | ".join(parts)

    def get_log_buffer(self) -> List[LogEntry]:
        """Get the in-memory log buffer.

        Returns:
            List of recent log entries
        """
        return self._log_buffer.copy()

    def clear_buffer(self):
        """Clear the in-memory log buffer."""
        self._log_buffer.clear()
        logger.info("Log buffer cleared")

    def get_logs_by_service(self, service_name: str) -> List[LogEntry]:
        """Get logs for a specific service.

        Args:
            service_name: Name of the service

        Returns:
            List of log entries for the service
        """
        return [entry for entry in self._log_buffer if entry.service_name == service_name]

    def get_logs_by_event_type(self, event_type: LogEventType) -> List[LogEntry]:
        """Get logs for a specific event type.

        Args:
            event_type: Type of event

        Returns:
            List of log entries for the event type
        """
        return [entry for entry in self._log_buffer if entry.event_type == event_type]

    def get_logs_by_trace_id(self, trace_id: str) -> List[LogEntry]:
        """Get logs for a specific trace ID.

        Args:
            trace_id: Trace ID

        Returns:
            List of log entries for the trace
        """
        return [entry for entry in self._log_buffer if entry.trace_id == trace_id]

    def get_error_logs(self) -> List[LogEntry]:
        """Get all error-level logs.

        Returns:
            List of error log entries
        """
        return [entry for entry in self._log_buffer if entry.level == LogLevel.ERROR]

    def get_performance_metrics(self) -> Dict[str, Any]:
        """Get aggregated performance metrics from logs.

        Returns:
            Dictionary with performance metrics
        """
        if not self._log_buffer:
            return {}

        # Filter successful service invocations
        successful_calls = [
            entry for entry in self._log_buffer
            if entry.event_type == LogEventType.SERVICE_INVOCATION_SUCCESS and entry.duration_ms is not None
        ]

        if not successful_calls:
            return {}

        durations = [entry.duration_ms for entry in successful_calls if entry.duration_ms is not None]
        if not durations:
            return {}

        total_duration = sum(durations)
        avg_duration = total_duration / len(durations)

        # Calculate percentiles
        sorted_durations = sorted(durations)
        p50_idx = int(0.5 * len(sorted_durations))
        p95_idx = int(0.95 * len(sorted_durations))
        p99_idx = int(0.99 * len(sorted_durations))

        p50 = sorted_durations[p50_idx] if sorted_durations else 0
        p95 = sorted_durations[min(p95_idx, len(sorted_durations) - 1)] if sorted_durations else 0
        p99 = sorted_durations[min(p99_idx, len(sorted_durations) - 1)] if sorted_durations else 0

        # Group by service
        service_stats = {}
        for entry in successful_calls:
            service = entry.service_name
            if service not in service_stats:
                service_stats[service] = []
            service_stats[service].append(entry.duration_ms)

        # Calculate service-specific metrics
        service_metrics = {}
        for service, service_durations in service_stats.items():
            service_metrics[service] = {
                "call_count": len(service_durations),
                "avg_duration": sum(service_durations) / len(service_durations),
                "min_duration": min(service_durations),
                "max_duration": max(service_durations),
                "p50_duration": sorted(service_durations)[int(0.5 * len(service_durations))],
                "p95_duration": sorted(service_durations)[min(int(0.95 * len(service_durations)), len(service_durations) - 1)],
                "p99_duration": sorted(service_durations)[min(int(0.99 * len(service_durations)), len(service_durations) - 1)]
            }

        return {
            "total_calls": len(successful_calls),
            "avg_duration": avg_duration,
            "min_duration": min(durations),
            "max_duration": max(durations),
            "p50_duration": p50,
            "p95_duration": p95,
            "p99_duration": p99,
            "service_metrics": service_metrics,
            "timestamp": datetime.utcnow().isoformat()
        }


class DaprLoggingService:
    """Service that integrates structured logging with Dapr service invocation."""

    def __init__(self, logging_service: LoggingService = None):
        self.logging_service = logging_service or LoggingService()

    async def invoke_with_logging(
        self,
        app_id: str,
        method: str,
        data: Optional[Dict[str, Any]] = None,
        content_type: str = "application/json",
        metadata: Optional[Dict[str, str]] = None,
        trace_id: Optional[str] = None,
        span_id: Optional[str] = None
    ) -> Any:
        """Invoke a Dapr service with comprehensive logging.

        Args:
            app_id: Target application ID
            method: Method to invoke
            data: Request data
            content_type: Content type of the request
            metadata: Additional metadata
            trace_id: Trace ID for correlation
            span_id: Span ID for correlation

        Returns:
            Service response
        """
        start_time = time.time()

        # Log invocation start
        self.logging_service.log_event(
            event_type=LogEventType.SERVICE_INVOCATION_START,
            service_name=app_id,
            method=method,
            trace_id=trace_id,
            span_id=span_id,
            request_data=data,
            tags={"invocation_type": "dapr_service_call"}
        )

        try:
            # Perform the service invocation
            result = await dapr_service_client.invoke_service(
                app_id=app_id,
                method=method,
                data=data,
                content_type=content_type,
                metadata=metadata
            )

            # Calculate duration
            duration_ms = (time.time() - start_time) * 1000

            # Log successful invocation
            self.logging_service.log_event(
                event_type=LogEventType.SERVICE_INVOCATION_SUCCESS,
                service_name=app_id,
                method=method,
                trace_id=trace_id,
                span_id=span_id,
                duration_ms=duration_ms,
                response_data=result,
                tags={"invocation_type": "dapr_service_call", "status": "success"}
            )

            return result

        except Exception as e:
            # Calculate duration
            duration_ms = (time.time() - start_time) * 1000

            # Log error
            self.logging_service.log_event(
                event_type=LogEventType.SERVICE_INVOCATION_ERROR,
                service_name=app_id,
                method=method,
                trace_id=trace_id,
                span_id=span_id,
                duration_ms=duration_ms,
                error_message=str(e),
                tags={"invocation_type": "dapr_service_call", "status": "error"}
            )

            raise

    def log_circuit_breaker_event(
        self,
        service_name: str,
        event_type: LogEventType,
        trace_id: Optional[str] = None,
        additional_info: Optional[Dict[str, Any]] = None
    ):
        """Log a circuit breaker event.

        Args:
            service_name: Name of the service
            event_type: Type of circuit breaker event
            trace_id: Trace ID for correlation
            additional_info: Additional information about the event
        """
        self.logging_service.log_event(
            event_type=event_type,
            service_name=service_name,
            method="circuit_breaker",
            trace_id=trace_id,
            metadata=additional_info
        )

    def log_retry_event(
        self,
        service_name: str,
        method: str,
        attempt_number: int,
        error_message: str,
        trace_id: Optional[str] = None
    ):
        """Log a retry attempt event.

        Args:
            service_name: Name of the service
            method: Method being retried
            attempt_number: Attempt number
            error_message: Error from previous attempt
            trace_id: Trace ID for correlation
        """
        self.logging_service.log_event(
            event_type=LogEventType.RETRY_ATTEMPT,
            service_name=service_name,
            method=method,
            trace_id=trace_id,
            metadata={
                "attempt_number": attempt_number,
                "error_message": error_message
            }
        )

    def log_timeout_event(
        self,
        service_name: str,
        method: str,
        timeout_duration: float,
        trace_id: Optional[str] = None
    ):
        """Log a timeout event.

        Args:
            service_name: Name of the service
            method: Method that timed out
            timeout_duration: Duration that caused timeout
            trace_id: Trace ID for correlation
        """
        self.logging_service.log_event(
            event_type=LogEventType.TIMEOUT_OCCURRED,
            service_name=service_name,
            method=method,
            trace_id=trace_id,
            metadata={"timeout_duration": timeout_duration}
        )

    def get_logging_metrics(self) -> Dict[str, Any]:
        """Get logging and performance metrics.

        Returns:
            Dictionary with logging metrics
        """
        return self.logging_service.get_performance_metrics()


# Global instance for dependency injection
logging_service = LoggingService()
dapr_logging_service = DaprLoggingService(logging_service)
