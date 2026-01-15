"""Comprehensive logging correlation with trace IDs.

This module provides logging middleware that correlates log entries with
distributed tracing, enabling end-to-end request tracking across services.
"""

import logging
import sys
import json
import time
from typing import Any, Dict, Optional, Callable
from datetime import datetime
from contextvars import ContextVar
from functools import wraps
import asyncio
from enum import Enum

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp
from starlette.responses import StreamingResponse
import structlog

from opentelemetry import trace
from opentelemetry.trace import format_trace_id, format_span_id

from src.middleware.tracing import tracing_service, get_trace_context

logger = logging.getLogger(__name__)

# Context variables for trace correlation
current_trace_id: ContextVar[str] = ContextVar("current_trace_id", default="")
current_span_id: ContextVar[str] = ContextVar("current_span_id", default="")
current_request_id: ContextVar[str] = ContextVar("current_request_id", default="")


class LogLevel(Enum):
    """Log levels for structured logging."""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class LogFormat(Enum):
    """Log formats supported."""

    JSON = "json"
    TEXT = "text"


class LoggingConfig:
    """Configuration for logging middleware."""

    def __init__(
        self,
        log_level: LogLevel = LogLevel.INFO,
        format: LogFormat = LogFormat.JSON,
        include_trace_context: bool = True,
        include_request_context: bool = True,
        include_response_context: bool = True,
        enable_correlation: bool = True,
        max_log_size: int = 1024 * 1024,  # 1MB
        enable_redaction: bool = True,
        sensitive_fields: list[str] = None,
        log_slow_requests: bool = True,
        slow_request_threshold: float = 1.0,  # seconds
    ):
        self.log_level = log_level
        self.format = format
        self.include_trace_context = include_trace_context
        self.include_request_context = include_request_context
        self.include_response_context = include_response_context
        self.enable_correlation = enable_correlation
        self.max_log_size = max_log_size
        self.enable_redaction = enable_redaction
        self.sensitive_fields = sensitive_fields or [
            "password", "token", "secret", "key", "auth", "authorization", "cookie", "bearer"
        ]
        self.log_slow_requests = log_slow_requests
        self.slow_request_threshold = slow_request_threshold


class StructuredLogger:
    """Structured logger with trace correlation."""

    def __init__(self, config: LoggingConfig = None):
        self.config = config or LoggingConfig()
        self.logger = self._setup_structured_logger()

    def _setup_structured_logger(self) -> logging.Logger:
        """Setup structured logger with processors."""
        # Configure structlog
        structlog.configure(
            processors=[
                structlog.stdlib.filter_by_level,
                structlog.stdlib.add_logger_name,
                structlog.stdlib.add_log_level,
                structlog.stdlib.PositionalArgumentsFormatter(),
                structlog.processors.TimeStamper(fmt="iso"),
                structlog.processors.StackInfoRenderer(),
                structlog.processors.format_exc_info,
                structlog.processors.UnicodeDecoder(),
                structlog.processors.JSONRenderer() if self.config.format == LogFormat.JSON else structlog.processors.KeyValueRenderer(),
            ],
            wrapper_class=structlog.stdlib.BoundLogger,
            logger_factory=structlog.stdlib.LoggerFactory(),
            cache_logger_on_first_use=True,
        )

        # Create logger
        logger = logging.getLogger("structured")
        logger.setLevel(self.config.log_level.value.upper())

        # Add handler if not already configured
        if not logger.handlers:
            handler = logging.StreamHandler(sys.stdout)
            logger.addHandler(handler)

        return logger

    def log(self, level: LogLevel, message: str, **kwargs) -> None:
        """Log a structured message with correlation context."""
        # Add trace context if available
        if self.config.include_trace_context:
            trace_ctx = get_trace_context()
            if trace_ctx:
                kwargs.update({
                    "trace_id": trace_ctx.get("trace_id"),
                    "span_id": trace_ctx.get("span_id"),
                })

        # Add request context if available
        if self.config.include_request_context and current_request_id.get():
            kwargs["request_id"] = current_request_id.get()

        # Redact sensitive information
        if self.config.enable_redaction:
            kwargs = self._redact_sensitive_data(kwargs)

        # Bound the logger with the context
        bound_logger = self.logger.bind(**kwargs)
        getattr(bound_logger, level.value)(message)

    def _redact_sensitive_data(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Redact sensitive information from log data."""
        if not self.config.enable_redaction:
            return data

        redacted = {}
        for key, value in data.items():
            if isinstance(key, str) and any(field in key.lower() for field in self.config.sensitive_fields):
                redacted[key] = "***REDACTED***"
            elif isinstance(value, dict):
                redacted[key] = self._redact_sensitive_data(value)
            elif isinstance(value, list):
                redacted[key] = [
                    self._redact_sensitive_data(item) if isinstance(item, dict) else item
                    for item in value
                ]
            else:
                redacted[key] = value

        return redacted


class LoggingMiddleware(BaseHTTPMiddleware):
    """Middleware for request/response logging with trace correlation."""

    def __init__(self, app: ASGIApp, config: LoggingConfig = None):
        super().__init__(app)
        self.config = config or LoggingConfig()
        self.structured_logger = StructuredLogger(self.config)

    async def dispatch(self, request: Request, call_next):
        """Process the request and log with correlation."""
        # Generate request ID if not present
        request_id = request.headers.get("x-request-id") or self._generate_request_id()
        current_request_id.set(request_id)

        # Set trace context in context variables
        trace_ctx = get_trace_context()
        if trace_ctx:
            current_trace_id.set(trace_ctx.get("trace_id", ""))
            current_span_id.set(trace_ctx.get("span_id", ""))

        # Log request start
        request_start_time = time.time()
        self._log_request_start(request, request_id)

        try:
            # Process the request
            response = await call_next(request)

            # Calculate duration
            duration = time.time() - request_start_time

            # Log request completion
            self._log_request_completion(request, response, duration, request_id)

            # Log slow request warning
            if self.config.log_slow_requests and duration > self.config.slow_request_threshold:
                self.structured_logger.log(
                    LogLevel.WARNING,
                    "Slow request detected",
                    request_id=request_id,
                    duration=round(duration, 3),
                    method=request.method,
                    path=request.url.path,
                    status_code=response.status_code
                )

            return response

        except Exception as e:
            # Calculate duration for failed requests
            duration = time.time() - request_start_time

            # Log request failure
            self._log_request_error(request, e, duration, request_id)
            raise

    def _log_request_start(self, request: Request, request_id: str):
        """Log the start of a request."""
        log_data = {
            "request_id": request_id,
            "event": "request_started",
            "method": request.method,
            "path": request.url.path,
            "query_params": self._safe_extract_params(dict(request.query_params)),
            "user_agent": request.headers.get("user-agent"),
            "remote_addr": self._get_client_ip(request),
        }

        if self.config.include_request_context:
            log_data.update({
                "content_type": request.headers.get("content-type"),
                "accept": request.headers.get("accept"),
            })

        self.structured_logger.log(LogLevel.INFO, "Request started", **log_data)

    def _log_request_completion(self, request: Request, response: Response, duration: float, request_id: str):
        """Log the completion of a request."""
        log_data = {
            "request_id": request_id,
            "event": "request_completed",
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration": round(duration, 3),
            "content_length": response.headers.get("content-length", len(getattr(response, "body", b""))),
        }

        if self.config.include_response_context:
            log_data.update({
                "content_type": response.headers.get("content-type"),
                "response_headers": self._extract_safe_headers(dict(response.headers)),
            })

        level = LogLevel.INFO if response.status_code < 400 else LogLevel.WARNING if response.status_code < 500 else LogLevel.ERROR
        self.structured_logger.log(level, "Request completed", **log_data)

    def _log_request_error(self, request: Request, error: Exception, duration: float, request_id: str):
        """Log a request error."""
        log_data = {
            "request_id": request_id,
            "event": "request_error",
            "method": request.method,
            "path": request.url.path,
            "duration": round(duration, 3),
            "error_type": type(error).__name__,
            "error_message": str(error),
        }

        self.structured_logger.log(LogLevel.ERROR, "Request failed", **log_data)

    def _get_client_ip(self, request: Request) -> str:
        """Get client IP address from request."""
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def _safe_extract_params(self, params: Dict[str, str]) -> Dict[str, str]:
        """Safely extract parameters, redacting sensitive ones."""
        if not self.config.enable_redaction:
            return params

        safe_params = {}
        for key, value in params.items():
            if any(field in key.lower() for field in self.config.sensitive_fields):
                safe_params[key] = "***REDACTED***"
            else:
                safe_params[key] = value

        return safe_params

    def _extract_safe_headers(self, headers: Dict[str, str]) -> Dict[str, str]:
        """Extract safe headers, redacting sensitive ones."""
        if not self.config.enable_redaction:
            return headers

        safe_headers = {}
        for key, value in headers.items():
            if any(field in key.lower() for field in self.config.sensitive_fields):
                safe_headers[key] = "***REDACTED***"
            else:
                safe_headers[key] = value

        return safe_headers

    def _generate_request_id(self) -> str:
        """Generate a unique request ID."""
        import uuid
        return str(uuid.uuid4())


class CorrelationIdMiddleware:
    """Middleware to manage correlation IDs across requests."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope, receive, send):
        """Process the request with correlation ID management."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Get or generate correlation ID
        headers = dict(scope.get("headers", []))
        correlation_id = headers.get(b"x-correlation-id", b"").decode() or self._generate_correlation_id()

        # Add correlation ID to scope for downstream access
        scope["correlation_id"] = correlation_id

        # Add to response headers
        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                # Add correlation ID to response headers
                headers = message.get("headers", [])
                headers.append((b"x-correlation-id", correlation_id.encode()))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)

    def _generate_correlation_id(self) -> str:
        """Generate a correlation ID."""
        import uuid
        return f"corr-{uuid.uuid4()}"


class ServiceLogger:
    """Service-level logger for consistent logging across services."""

    def __init__(self, service_name: str, config: LoggingConfig = None):
        self.service_name = service_name
        self.config = config or LoggingConfig()
        self.structured_logger = StructuredLogger(self.config)

    def log_event(
        self,
        event_type: str,
        level: LogLevel = LogLevel.INFO,
        message: str = "",
        **kwargs
    ) -> None:
        """Log a service event with correlation context."""
        log_data = {
            "service": self.service_name,
            "event_type": event_type,
            **kwargs
        }

        # Add trace context if available
        if self.config.include_trace_context:
            trace_ctx = get_trace_context()
            if trace_ctx:
                log_data.update({
                    "trace_id": trace_ctx.get("trace_id"),
                    "span_id": trace_ctx.get("span_id"),
                })

        # Add request context if available
        if self.config.include_request_context and current_request_id.get():
            log_data["request_id"] = current_request_id.get()

        # Redact sensitive information
        if self.config.enable_redaction:
            log_data = self._redact_sensitive_data(log_data)

        self.structured_logger.log(level, message or event_type, **log_data)

    def log_service_call(
        self,
        target_service: str,
        method: str,
        status_code: Optional[int] = None,
        duration: Optional[float] = None,
        error: Optional[Exception] = None,
        **kwargs
    ) -> None:
        """Log a service call with detailed context."""
        event_type = "service_call_completed" if status_code else "service_call_started"
        level = LogLevel.INFO
        message = f"Service call to {target_service} {method}"

        if error:
            level = LogLevel.ERROR
            event_type = "service_call_error"
            message = f"Service call to {target_service} {method} failed: {str(error)}"
        elif status_code and status_code >= 500:
            level = LogLevel.ERROR
            event_type = "service_call_error"
            message = f"Service call to {target_service} {method} failed with status {status_code}"
        elif status_code and status_code >= 400:
            level = LogLevel.WARNING
            event_type = "service_call_warning"
            message = f"Service call to {target_service} {method} returned status {status_code}"

        log_data = {
            "target_service": target_service,
            "method": method,
            "status_code": status_code,
            "duration": round(duration, 3) if duration else None,
            "error_type": type(error).__name__ if error else None,
            **kwargs
        }

        self.log_event(event_type, level, message, **log_data)

    def _redact_sensitive_data(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Redact sensitive information from log data."""
        if not self.config.enable_redaction:
            return data

        redacted = {}
        for key, value in data.items():
            if isinstance(key, str) and any(field in key.lower() for field in self.config.sensitive_fields):
                redacted[key] = "***REDACTED***"
            elif isinstance(value, dict):
                redacted[key] = self._redact_sensitive_data(value)
            elif isinstance(value, list):
                redacted[key] = [
                    self._redact_sensitive_data(item) if isinstance(item, dict) else item
                    for item in value
                ]
            else:
                redacted[key] = value

        return redacted


class DaprLoggingInterceptor:
    """Interceptor for logging Dapr service invocations with correlation."""

    def __init__(self, service_logger: ServiceLogger):
        self.service_logger = service_logger

    async def log_dapr_call(
        self,
        app_id: str,
        method: str,
        data: Any,
        call_next: Callable,
        **kwargs
    ):
        """Log Dapr service call with correlation."""
        start_time = time.time()

        # Log call start
        self.service_logger.log_service_call(
            target_service=app_id,
            method=method,
            event_type="dapr_call_started",
            **kwargs
        )

        try:
            # Execute the call
            result = await call_next(app_id, method, data)

            # Calculate duration
            duration = time.time() - start_time

            # Log successful completion
            self.service_logger.log_service_call(
                target_service=app_id,
                method=method,
                status_code=200,  # Assuming success
                duration=duration,
                **kwargs
            )

            return result

        except Exception as e:
            # Calculate duration for failed calls
            duration = time.time() - start_time

            # Log error
            self.service_logger.log_service_call(
                target_service=app_id,
                method=method,
                status_code=500,
                duration=duration,
                error=e,
                **kwargs
            )

            raise


def setup_logging_middleware(app: FastAPI, config: LoggingConfig = None):
    """Setup logging middleware for FastAPI application."""
    config = config or LoggingConfig()

    # Set up structured logging
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            structlog.processors.JSONRenderer() if config.format == LogFormat.JSON else structlog.processors.KeyValueRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Add correlation ID middleware first
    app.add_middleware(CorrelationIdMiddleware)

    # Add logging middleware
    app.add_middleware(LoggingMiddleware, config=config)

    # Set root logger level
    logging.basicConfig(level=config.log_level.value.upper())
    logger.info("Logging middleware setup completed")


def get_service_logger(service_name: str, config: LoggingConfig = None) -> ServiceLogger:
    """Get a service logger instance."""
    return ServiceLogger(service_name, config)


def log_function_call(service_logger: ServiceLogger = None, service_name: str = "unknown"):
    """Decorator to log function calls with correlation."""
    def decorator(func):
        logger_instance = service_logger or get_service_logger(service_name)

        @wraps(func)
        async def async_wrapper(*args, **kwargs):
            start_time = time.time()
            func_name = f"{func.__module__}.{func.__qualname__}"

            # Log function start
            logger_instance.log_event(
                event_type="function_call_started",
                level=LogLevel.INFO,
                message=f"Calling function {func_name}",
                function=func_name
            )

            try:
                result = await func(*args, **kwargs)
                duration = time.time() - start_time

                # Log successful completion
                logger_instance.log_event(
                    event_type="function_call_completed",
                    level=LogLevel.INFO,
                    message=f"Function {func_name} completed successfully",
                    function=func_name,
                    duration=round(duration, 3)
                )

                return result

            except Exception as e:
                duration = time.time() - start_time

                # Log error
                logger_instance.log_event(
                    event_type="function_call_error",
                    level=LogLevel.ERROR,
                    message=f"Function {func_name} failed: {str(e)}",
                    function=func_name,
                    duration=round(duration, 3),
                    error_type=type(e).__name__
                )

                raise

        @wraps(func)
        def sync_wrapper(*args, **kwargs):
            start_time = time.time()
            func_name = f"{func.__module__}.{func.__qualname__}"

            # Log function start
            logger_instance.log_event(
                event_type="function_call_started",
                level=LogLevel.INFO,
                message=f"Calling function {func_name}",
                function=func_name
            )

            try:
                result = func(*args, **kwargs)
                duration = time.time() - start_time

                # Log successful completion
                logger_instance.log_event(
                    event_type="function_call_completed",
                    level=LogLevel.INFO,
                    message=f"Function {func_name} completed successfully",
                    function=func_name,
                    duration=round(duration, 3)
                )

                return result

            except Exception as e:
                duration = time.time() - start_time

                # Log error
                logger_instance.log_event(
                    event_type="function_call_error",
                    level=LogLevel.ERROR,
                    message=f"Function {func_name} failed: {str(e)}",
                    function=func_name,
                    duration=round(duration, 3),
                    error_type=type(e).__name__
                )

                raise

        # Return the appropriate wrapper based on function type
        if asyncio.iscoroutinefunction(func):
            return async_wrapper
        else:
            return sync_wrapper

    return decorator


# Global logger instance for general use
correlation_logger = get_service_logger("correlation-service")
