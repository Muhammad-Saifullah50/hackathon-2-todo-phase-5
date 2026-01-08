"""Kafka/Redpanda event primitives.

This module provides:
- A thin producer wrapper for publishing validated events
- A thin consumer wrapper with manual commit semantics
- Basic validation helpers
- Error handling with dead letter queue support
- Metrics and monitoring support

It intentionally keeps responsibilities small; domain-specific handlers live in
service modules.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Any, Callable, TypeVar
from uuid import uuid4

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from pydantic import BaseModel, ValidationError

from src.core.kafka_config import kafka_settings
from src.core.logging import get_logger, get_request_id


logger = get_logger(__name__)

TModel = TypeVar("TModel", bound=BaseModel)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_event_id() -> str:
    return str(uuid4())


def validate_event(model: type[TModel], payload: dict[str, Any]) -> TModel:
    """Validate a dict payload into a Pydantic event model."""

    return model.model_validate(payload)


def serialize_event(event: BaseModel) -> bytes:
    """Serialize event to JSON bytes."""

    return event.model_dump_json().encode("utf-8")


class EventProducer:
    """Kafka event producer wrapper with metrics and error handling."""

    def __init__(self, *, client_id: str = "todomore-backend") -> None:
        self._producer = AIOKafkaProducer(
            bootstrap_servers=kafka_settings.KAFKA_BOOTSTRAP_SERVERS,
            client_id=client_id,
            security_protocol=kafka_settings.KAFKA_SECURITY_PROTOCOL,
            sasl_mechanism=kafka_settings.KAFKA_SASL_MECHANISM,
            sasl_plain_username=kafka_settings.KAFKA_SASL_USERNAME,
            sasl_plain_password=kafka_settings.KAFKA_SASL_PASSWORD,
            value_serializer=lambda v: json.dumps(v).encode("utf-8"),
        )
        self._metrics = {
            "events_sent": 0,
            "events_failed": 0,
            "total_send_time": 0.0,
        }

    async def start(self) -> None:
        await self._producer.start()

    async def stop(self) -> None:
        await self._producer.stop()

    async def send_event(self, *, topic: str, key: str | None, event: BaseModel) -> None:
        """Send a Pydantic event model with metrics and error handling."""
        start_time = time.time()
        event_type = event.__class__.__name__

        try:
            await self._producer.send_and_wait(
                topic,
                value=event.model_dump(mode="json"),
                key=key.encode("utf-8") if key else None,
            )
            self._metrics["events_sent"] += 1
            self._metrics["total_send_time"] += time.time() - start_time

            # Update Prometheus metrics
            from src.core.metrics import EVENTS_SENT_COUNTER, EVENT_SEND_DURATION_HISTOGRAM
            EVENTS_SENT_COUNTER.labels(topic=topic, event_type=event_type).inc()
            EVENT_SEND_DURATION_HISTOGRAM.labels(topic=topic, event_type=event_type).observe(
                time.time() - start_time
            )

            logger.info(
                "Event sent successfully",
                extra={
                    "topic": topic,
                    "event_type": event_type,
                    "event_id": getattr(event, "event_id", "unknown"),
                    "send_time_ms": round((time.time() - start_time) * 1000, 2),
                    "request_id": get_request_id(),
                },
            )
        except Exception as e:
            self._metrics["events_failed"] += 1

            # Update Prometheus metrics for failure
            from src.core.metrics import EVENTS_FAILED_COUNTER
            EVENTS_FAILED_COUNTER.labels(topic=topic, event_type=event_type).inc()

            logger.error(
                "Failed to send event",
                extra={
                    "topic": topic,
                    "event_type": event_type,
                    "event_id": getattr(event, "event_id", "unknown"),
                    "error": str(e),
                    "request_id": get_request_id(),
                },
            )
            raise

    def get_metrics(self) -> dict[str, Any]:
        """Get producer metrics."""
        avg_send_time = (
            self._metrics["total_send_time"] / self._metrics["events_sent"]
            if self._metrics["events_sent"] > 0
            else 0.0
        )
        return {
            "events_sent": self._metrics["events_sent"],
            "events_failed": self._metrics["events_failed"],
            "average_send_time_ms": round(avg_send_time * 1000, 2),
        }


class EventConsumer:
    """Kafka consumer wrapper with manual commits, DLQ, and metrics."""

    def __init__(
        self,
        *,
        topic: str,
        group_id: str,
        client_id: str,
        value_model: type[TModel],
        max_retries: int = 3,
        dlq_topic: str | None = None,
    ) -> None:
        self.topic = topic
        self.group_id = group_id
        self.value_model = value_model
        self.max_retries = max_retries
        self.dlq_topic = dlq_topic or kafka_settings.DLQ_TOPIC

        self._consumer = AIOKafkaConsumer(
            topic,
            bootstrap_servers=kafka_settings.KAFKA_BOOTSTRAP_SERVERS,
            group_id=group_id,
            client_id=client_id,
            enable_auto_commit=False,
            security_protocol=kafka_settings.KAFKA_SECURITY_PROTOCOL,
            sasl_mechanism=kafka_settings.KAFKA_SASL_MECHANISM,
            sasl_plain_username=kafka_settings.KAFKA_SASL_USERNAME,
            sasl_plain_password=kafka_settings.KAFKA_SASL_PASSWORD,
            value_deserializer=lambda b: json.loads(b.decode("utf-8")),
        )

        # DLQ producer for failed events
        self._dlq_producer = AIOKafkaProducer(
            bootstrap_servers=kafka_settings.KAFKA_BOOTSTRAP_SERVERS,
            client_id=f"{client_id}-dlq",
            security_protocol=kafka_settings.KAFKA_SECURITY_PROTOCOL,
            sasl_mechanism=kafka_settings.KAFKA_SASL_MECHANISM,
            sasl_plain_username=kafka_settings.KAFKA_SASL_USERNAME,
            sasl_plain_password=kafka_settings.KAFKA_SASL_PASSWORD,
            value_serializer=lambda v: json.dumps(v).encode("utf-8"),
        )

        self._metrics = {
            "events_processed": 0,
            "events_failed": 0,
            "events_dlq": 0,
            "invalid_events": 0,
        }

    async def start(self) -> None:
        await self._consumer.start()
        await self._dlq_producer.start()

    async def stop(self) -> None:
        await self._consumer.stop()
        await self._dlq_producer.stop()

    async def _send_to_dlq(self, msg: Any, error: Exception) -> None:
        """Send failed message to dead letter queue."""
        try:
            dlq_message = {
                "original_topic": msg.topic,
                "partition": msg.partition,
                "offset": msg.offset,
                "timestamp": msg.timestamp,
                "value": msg.value,
                "error": str(error),
                "processed_at": utcnow().isoformat(),
                "attempts": getattr(error, "attempts", 1),
            }
            await self._dlq_producer.send_and_wait(self.dlq_topic, value=dlq_message)
            self._metrics["events_dlq"] += 1
            logger.warning(
                "Message sent to DLQ",
                extra={
                    "original_topic": msg.topic,
                    "dlq_topic": self.dlq_topic,
                    "error": str(error),
                    "request_id": get_request_id(),
                },
            )
        except Exception as dlq_error:
            logger.error(
                "Failed to send message to DLQ",
                extra={
                    "original_topic": msg.topic,
                    "dlq_topic": self.dlq_topic,
                    "error": str(dlq_error),
                    "request_id": get_request_id(),
                },
            )

    async def run(self, handler: Callable[[TModel], Any]) -> None:
        """Continuously consume and handle messages with error handling and DLQ."""
        async for msg in self._consumer:
            start_time = time.time()
            event_type = self.value_model.__name__

            try:
                event = validate_event(self.value_model, msg.value)
            except ValidationError as e:
                logger.error(
                    "Invalid event payload; sending to DLQ",
                    extra={
                        "topic": msg.topic,
                        "partition": msg.partition,
                        "offset": msg.offset,
                        "error": str(e),
                        "request_id": get_request_id(),
                    },
                )
                self._metrics["invalid_events"] += 1

                # Update Prometheus metrics for validation error
                from src.core.metrics import INVALID_EVENTS_COUNTER, EVENTS_FAILED_COUNTER_CONSUMER
                INVALID_EVENTS_COUNTER.labels(topic=msg.topic).inc()
                EVENTS_FAILED_COUNTER_CONSUMER.labels(
                    topic=msg.topic, event_type=event_type, reason="validation_error"
                ).inc()

                await self._send_to_dlq(msg, e)
                await self._consumer.commit()
                continue

            # Add retry logic with circuit breaker pattern
            success = False
            attempts = 0
            last_error = None

            while attempts < self.max_retries and not success:
                attempts += 1
                try:
                    await maybe_await(handler(event))
                    success = True
                except Exception as e:  # noqa: BLE001
                    last_error = e
                    logger.warning(
                        f"Event handler failed (attempt {attempts}/{self.max_retries})",
                        extra={
                            "topic": msg.topic,
                            "partition": msg.partition,
                            "offset": msg.offset,
                            "error": str(e),
                            "attempts": attempts,
                            "request_id": get_request_id(),
                        },
                    )

                    if attempts >= self.max_retries:
                        logger.error(
                            "Event handler failed after max retries; sending to DLQ",
                            extra={
                                "topic": msg.topic,
                                "partition": msg.partition,
                                "offset": msg.offset,
                                "error": str(e),
                                "attempts": attempts,
                                "request_id": get_request_id(),
                            },
                        )
                        self._metrics["events_failed"] += 1

                        # Update Prometheus metrics for handler error
                        from src.core.metrics import EVENTS_FAILED_COUNTER_CONSUMER
                        EVENTS_FAILED_COUNTER_CONSUMER.labels(
                            topic=msg.topic, event_type=event_type, reason="handler_error"
                        ).inc()

                        await self._send_to_dlq(msg, e)
                    else:
                        # Wait before retry (exponential backoff)
                        await asyncio.sleep(2 ** attempts)

            if success:
                self._metrics["events_processed"] += 1

                # Update Prometheus metrics for successful processing
                from src.core.metrics import EVENTS_PROCESSED_COUNTER, EVENT_PROCESSING_DURATION_HISTOGRAM
                EVENTS_PROCESSED_COUNTER.labels(topic=msg.topic, event_type=event_type).inc()
                EVENT_PROCESSING_DURATION_HISTOGRAM.labels(
                    topic=msg.topic, event_type=event_type
                ).observe(time.time() - start_time)

                await self._consumer.commit()
            else:
                # If all retries failed, don't commit to allow reprocessing
                # unless we sent to DLQ, in which case we commit
                if attempts >= self.max_retries:
                    await self._consumer.commit()

    def get_metrics(self) -> dict[str, Any]:
        """Get consumer metrics."""
        return {
            "events_processed": self._metrics["events_processed"],
            "events_failed": self._metrics["events_failed"],
            "events_dlq": self._metrics["events_dlq"],
            "invalid_events": self._metrics["invalid_events"],
        }


async def maybe_await(result: Any) -> Any:
    if callable(getattr(result, "__await__", None)):
        return await result
    return result
