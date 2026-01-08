"""Metrics and monitoring for event system.

Provides Prometheus-style metrics for event processing performance.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.core.events import EventProducer, EventConsumer

from prometheus_client import Counter, Histogram, Gauge, CollectorRegistry, generate_latest
from prometheus_client.utils import INF


# Event producer metrics
EVENTS_SENT_COUNTER = Counter(
    "event_producer_sent_total",
    "Total number of events sent by producer",
    ["topic", "event_type"]
)

EVENTS_FAILED_COUNTER = Counter(
    "event_producer_failed_total",
    "Total number of events failed to send",
    ["topic", "event_type"]
)

EVENT_SEND_DURATION_HISTOGRAM = Histogram(
    "event_producer_send_duration_seconds",
    "Time spent sending events",
    ["topic", "event_type"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, INF)
)

# Event consumer metrics
EVENTS_PROCESSED_COUNTER = Counter(
    "event_consumer_processed_total",
    "Total number of events processed by consumer",
    ["topic", "event_type"]
)

EVENTS_FAILED_COUNTER_CONSUMER = Counter(
    "event_consumer_failed_total",
    "Total number of events failed processing",
    ["topic", "event_type", "reason"]  # reason: handler_error, validation_error
)

EVENTS_DLQ_COUNTER = Counter(
    "event_consumer_dlq_total",
    "Total number of events sent to dead letter queue",
    ["topic", "original_topic"]
)

INVALID_EVENTS_COUNTER = Counter(
    "event_consumer_invalid_total",
    "Total number of invalid events received",
    ["topic"]
)

EVENT_PROCESSING_DURATION_HISTOGRAM = Histogram(
    "event_consumer_processing_duration_seconds",
    "Time spent processing events",
    ["topic", "event_type"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, INF)
)

ACTIVE_CONSUMERS_GAUGE = Gauge(
    "event_consumers_active",
    "Number of active event consumers"
)

ACTIVE_PRODUCERS_GAUGE = Gauge(
    "event_producers_active",
    "Number of active event producers"
)


def register_producer_metrics(producer: EventProducer, topic: str) -> None:
    """Register metrics for an event producer."""
    ACTIVE_PRODUCERS_GAUGE.inc()

    # Get current metrics from producer
    metrics = producer.get_metrics()

    # Update Prometheus metrics
    EVENTS_SENT_COUNTER.labels(topic=topic, event_type="unknown").inc(metrics["events_sent"])
    EVENTS_FAILED_COUNTER.labels(topic=topic, event_type="unknown").inc(metrics["events_failed"])


def register_consumer_metrics(consumer: EventConsumer, topic: str) -> None:
    """Register metrics for an event consumer."""
    ACTIVE_CONSUMERS_GAUGE.inc()

    # Get current metrics from consumer
    metrics = consumer.get_metrics()

    # Update Prometheus metrics
    EVENTS_PROCESSED_COUNTER.labels(topic=topic, event_type="unknown").inc(metrics["events_processed"])
    EVENTS_FAILED_COUNTER_CONSUMER.labels(topic=topic, event_type="unknown", reason="handler_error").inc(metrics["events_failed"])
    EVENTS_DLQ_COUNTER.labels(topic=topic, original_topic=topic).inc(metrics["events_dlq"])
    INVALID_EVENTS_COUNTER.labels(topic=topic).inc(metrics["invalid_events"])


def get_metrics() -> bytes:
    """Get current metrics in Prometheus format."""
    return generate_latest()


def get_registry() -> CollectorRegistry:
    """Get the metrics registry."""
    return CollectorRegistry.default_registry