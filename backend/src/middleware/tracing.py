"""Distributed tracing middleware for Dapr integration.

This module provides distributed tracing capabilities across all services
using Dapr's built-in tracing functionality and OpenTelemetry integration.
"""

import logging
import time
from typing import Any, Dict, Optional, Callable
from functools import wraps
import asyncio
from contextlib import contextmanager

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp
import opentelemetry.trace
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.propagate import set_global_textmap
from opentelemetry.propagators.textmap import CarrierT
from opentelemetry.semconv.trace import SpanAttributes
from opentelemetry.context import attach, detach, set_value

from dapr.conf import settings
from dapr.ext.grpc import AppCallbackServicer
from dapr.proto import api_v1

logger = logging.getLogger(__name__)


class TracingConfig:
    """Configuration for distributed tracing."""

    def __init__(
        self,
        enabled: bool = True,
        service_name: str = "todomore-backend",
        otlp_endpoint: str = "http://jaeger:4317",  # Default Jaeger endpoint
        sample_rate: float = 1.0,  # 100% sampling for development
        propagation_format: str = "w3c",  # W3C Trace Context
        trace_timeout: float = 30.0,  # seconds
        export_batch_size: int = 512,
        max_export_batch_size: int = 512
    ):
        self.enabled = enabled
        self.service_name = service_name
        self.otlp_endpoint = otlp_endpoint
        self.sample_rate = sample_rate
        self.propagation_format = propagation_format
        self.trace_timeout = trace_timeout
        self.export_batch_size = export_batch_size
        self.max_export_batch_size = max_export_batch_size


class DistributedTracingMiddleware(BaseHTTPMiddleware):
    """Middleware for distributed tracing across HTTP requests."""

    def __init__(self, app: ASGIApp, config: TracingConfig = None):
        super().__init__(app)
        self.config = config or TracingConfig()
        self.tracer = trace.get_tracer(__name__) if self.config.enabled else None

    async def dispatch(self, request: Request, call_next):
        if not self.config.enabled:
            return await call_next(request)

        # Start a new trace span for the request
        span_name = f"HTTP {request.method} {request.url.path}"

        with self.tracer.start_as_current_span(span_name) as span:
            # Add request attributes to the span
            span.set_attribute(SpanAttributes.HTTP_METHOD, request.method)
            span.set_attribute(SpanAttributes.HTTP_URL, str(request.url))
            span.set_attribute(SpanAttributes.HTTP_USER_AGENT, request.headers.get("user-agent", ""))
            span.set_attribute(SpanAttributes.HTTP_CLIENT_IP, request.client.host if request.client else "")

            # Add trace context to request state for downstream use
            request.state.trace_id = span.get_span_context().trace_id
            request.state.span_id = span.get_span_context().span_id

            try:
                # Process the request
                start_time = time.time()
                response = await call_next(request)
                duration = time.time() - start_time

                # Add response attributes
                span.set_attribute(SpanAttributes.HTTP_STATUS_CODE, response.status_code)
                span.set_attribute("http.response.duration", duration)

                # Set span status based on response code
                if 400 <= response.status_code < 500:
                    span.set_status(trace.Status(trace.StatusCode.ERROR))
                elif 500 <= response.status_code < 600:
                    span.set_status(trace.Status(trace.StatusCode.ERROR))
                else:
                    span.set_status(trace.Status(trace.StatusCode.OK))

                return response

            except Exception as e:
                # Record exception in the span
                span.record_exception(e)
                span.set_status(trace.Status(trace.StatusCode.ERROR))
                span.set_attribute("error.type", type(e).__name__)
                span.set_attribute("error.message", str(e))
                raise


class TracingService:
    """Service for managing distributed tracing across the application."""

    def __init__(self, config: TracingConfig = None):
        self.config = config or TracingConfig()
        self._tracer_provider: Optional[TracerProvider] = None
        self._initialized = False

    def initialize_tracing(self):
        """Initialize the tracing provider and exporters."""
        if not self.config.enabled or self._initialized:
            return

        # Configure the tracer provider
        self._tracer_provider = TracerProvider(
            resource=Resource.create({
                "service.name": self.config.service_name,
                "telemetry.sdk.language": "python",
            })
        )

        # Configure the OTLP exporter
        otlp_exporter = OTLPSpanExporter(endpoint=self.config.otlp_endpoint)

        # Add the exporter to the tracer provider
        span_processor = BatchSpanProcessor(
            otlp_exporter,
            max_export_batch_size=self.config.max_export_batch_size,
            scheduled_delay_millis=int(self.config.export_batch_size * 1000)  # Convert to milliseconds
        )

        self._tracer_provider.add_span_processor(span_processor)

        # Set the global tracer provider
        trace.set_tracer_provider(self._tracer_provider)

        # Set up global text map propagator (for context propagation)
        from opentelemetry.propagators.composite import CompositePropagator
        from opentelemetry.baggage.propagation import BaggagePropagator
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

        if self.config.propagation_format == "w3c":
            propagator = CompositePropagator([TraceContextTextMapPropagator(), BaggagePropagator()])
        else:
            propagator = TraceContextTextMapPropagator()

        set_global_textmap(propagator)

        self._initialized = True
        logger.info(f"Distributed tracing initialized for service: {self.config.service_name}")

    def shutdown_tracing(self):
        """Shutdown the tracing provider."""
        if self._tracer_provider:
            self._tracer_provider.shutdown()
            self._initialized = False
            logger.info("Distributed tracing shut down")

    def get_tracer(self, name: str) -> trace.Tracer:
        """Get a tracer instance."""
        if not self.config.enabled:
            # Return a no-op tracer if tracing is disabled
            return trace.NoOpTracer()
        return trace.get_tracer(name)

    def trace_function(self, name: str = None, attributes: Dict[str, Any] = None):
        """Decorator to trace function execution."""
        def decorator(func):
            if not self.config.enabled:
                return func

            @wraps(func)
            async def async_wrapper(*args, **kwargs):
                tracer = self.get_tracer(func.__module__)
                span_name = name or f"{func.__module__}.{func.__name__}"

                with tracer.start_as_current_span(span_name) as span:
                    # Add custom attributes if provided
                    if attributes:
                        for key, value in attributes.items():
                            span.set_attribute(key, value)

                    # Add function parameters as attributes
                    for i, arg in enumerate(args):
                        span.set_attribute(f"arg.{i}", str(arg)[:100])  # Limit length

                    for key, value in kwargs.items():
                        span.set_attribute(f"kwarg.{key}", str(value)[:100])  # Limit length

                    try:
                        result = await func(*args, **kwargs)
                        span.set_status(trace.Status(trace.StatusCode.OK))
                        return result
                    except Exception as e:
                        span.record_exception(e)
                        span.set_status(trace.Status(trace.StatusCode.ERROR))
                        span.set_attribute("error.type", type(e).__name__)
                        span.set_attribute("error.message", str(e))
                        raise

            @wraps(func)
            def sync_wrapper(*args, **kwargs):
                tracer = self.get_tracer(func.__module__)
                span_name = name or f"{func.__module__}.{func.__name__}"

                with tracer.start_as_current_span(span_name) as span:
                    # Add custom attributes if provided
                    if attributes:
                        for key, value in attributes.items():
                            span.set_attribute(key, value)

                    # Add function parameters as attributes
                    for i, arg in enumerate(args):
                        span.set_attribute(f"arg.{i}", str(arg)[:100])  # Limit length

                    for key, value in kwargs.items():
                        span.set_attribute(f"kwarg.{key}", str(value)[:100])  # Limit length

                    try:
                        result = func(*args, **kwargs)
                        span.set_status(trace.Status(trace.StatusCode.OK))
                        return result
                    except Exception as e:
                        span.record_exception(e)
                        span.set_status(trace.Status(trace.StatusCode.ERROR))
                        span.set_attribute("error.type", type(e).__name__)
                        span.set_attribute("error.message", str(e))
                        raise

            # Return the appropriate wrapper based on function type
            if asyncio.iscoroutinefunction(func):
                return async_wrapper
            else:
                return sync_wrapper

        return decorator

    @contextmanager
    def trace_block(self, name: str, attributes: Dict[str, Any] = None):
        """Context manager for tracing a block of code."""
        if not self.config.enabled:
            yield
            return

        tracer = self.get_tracer(__name__)

        with tracer.start_as_current_span(name) as span:
            if attributes:
                for key, value in attributes.items():
                    span.set_attribute(key, value)
            yield span

    def add_attributes_to_current_span(self, attributes: Dict[str, Any]):
        """Add attributes to the current active span."""
        if not self.config.enabled:
            return

        span = trace.get_current_span()
        if span and span.is_recording():
            for key, value in attributes.items():
                span.set_attribute(key, value)

    def record_exception_in_current_span(self, exception: Exception):
        """Record an exception in the current active span."""
        if not self.config.enabled:
            return

        span = trace.get_current_span()
        if span and span.is_recording():
            span.record_exception(exception)
            span.set_status(trace.Status(trace.StatusCode.ERROR))

    def get_current_trace_context(self) -> Dict[str, Any]:
        """Get the current trace context."""
        if not self.config.enabled:
            return {}

        span = trace.get_current_span()
        span_context = span.get_span_context() if span else None

        if span_context:
            return {
                "trace_id": f"{span_context.trace_id:032x}",
                "span_id": f"{span_context.span_id:016x}",
                "trace_flags": f"{span_context.trace_flags:02x}",
                "is_valid": span_context.is_valid
            }

        return {}

    def inject_trace_context(self, carrier: CarrierT) -> CarrierT:
        """Inject trace context into a carrier."""
        if not self.config.enabled:
            return carrier

        from opentelemetry.propagate import inject
        inject(carrier)
        return carrier

    def extract_trace_context(self, carrier: CarrierT) -> Optional[trace.SpanContext]:
        """Extract trace context from a carrier."""
        if not self.config.enabled:
            return None

        from opentelemetry.propagate import extract
        context = extract(carrier)
        # Return the span context from the extracted context
        return trace.get_current_span(context).get_span_context() if trace.get_current_span(context) else None


class DaprTracingInterceptor:
    """Interceptor for tracing Dapr service invocations."""

    def __init__(self, tracing_service: TracingService):
        self.tracing_service = tracing_service

    async def intercept_dapr_call(self, app_id: str, method: str, data: Any, call_next):
        """Intercept Dapr service calls for tracing."""
        if not self.tracing_service.config.enabled:
            return await call_next(app_id, method, data)

        tracer = self.tracing_service.get_tracer("dapr.client")
        span_name = f"DAPR/{app_id}/{method}"

        with tracer.start_as_current_span(span_name) as span:
            # Add Dapr-specific attributes
            span.set_attribute("dapr.app_id", app_id)
            span.set_attribute("dapr.method", method)
            span.set_attribute("dapr.component", "service_invocation")

            try:
                result = await call_next(app_id, method, data)
                span.set_status(trace.Status(trace.StatusCode.OK))
                return result
            except Exception as e:
                span.record_exception(e)
                span.set_status(trace.Status(trace.StatusCode.ERROR))
                span.set_attribute("error.type", type(e).__name__)
                span.set_attribute("error.message", str(e))
                raise


# Global instance for dependency injection
tracing_service = TracingService()


def setup_tracing_middleware(app: FastAPI):
    """Setup tracing middleware for FastAPI application."""
    config = TracingConfig()
    if config.enabled:
        # Initialize tracing
        tracing_service.initialize_tracing()

        # Add the tracing middleware
        app.add_middleware(DistributedTracingMiddleware, config=config)

        # Instrument FastAPI automatically
        FastAPIInstrumentor.instrument_app(app, tracer_provider=tracing_service._tracer_provider)

        logger.info("Tracing middleware setup completed")


def cleanup_tracing():
    """Cleanup tracing resources."""
    tracing_service.shutdown_tracing()


# Convenience decorators and utilities
def trace_function(name: str = None, attributes: Dict[str, Any] = None):
    """Decorator to trace function execution."""
    return tracing_service.trace_function(name, attributes)


def trace_block(name: str, attributes: Dict[str, Any] = None):
    """Context manager for tracing a block of code."""
    return tracing_service.trace_block(name, attributes)


def add_attributes(attributes: Dict[str, Any]):
    """Add attributes to the current active span."""
    tracing_service.add_attributes_to_current_span(attributes)


def record_exception(exception: Exception):
    """Record an exception in the current active span."""
    tracing_service.record_exception_in_current_span(exception)


def get_trace_context() -> Dict[str, Any]:
    """Get the current trace context."""
    return tracing_service.get_current_trace_context()
