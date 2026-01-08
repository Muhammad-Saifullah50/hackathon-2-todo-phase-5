"""Kafka/Redpanda configuration.

This module centralizes Kafka settings used by event producers and consumers.
The project targets Redpanda (Kafka-compatible) for local development and cloud
deployment.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class KafkaSettings(BaseSettings):
    """Settings for connecting to Kafka/Redpanda."""

    # Connection
    KAFKA_BOOTSTRAP_SERVERS: str = "localhost:9092"

    # Optional security settings (e.g., Redpanda Cloud)
    KAFKA_SECURITY_PROTOCOL: str | None = None  # e.g. "SASL_SSL"
    KAFKA_SASL_MECHANISM: str | None = None  # e.g. "SCRAM-SHA-256"
    KAFKA_SASL_USERNAME: str | None = None
    KAFKA_SASL_PASSWORD: str | None = None

    # Topics
    TASK_EVENTS_TOPIC: str = "task-events"
    RECURRING_TASKS_TOPIC: str = "recurring-tasks"
    REMINDERS_TOPIC: str = "reminders"
    DLQ_TOPIC: str = "dead-letter"
    TASK_UPDATES_TOPIC: str = "task-updates"
    AUDIT_LOGS_TOPIC: str = "audit-logs"

    # Consumer groups
    RECURRING_TASK_CONSUMER_GROUP: str = "recurring-task-service"
    NOTIFICATION_CONSUMER_GROUP: str = "notification-service"
    AUDIT_CONSUMER_GROUP: str = "audit-service"
    WEBSOCKET_CONSUMER_GROUP: str = "websocket-service"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


kafka_settings = KafkaSettings()  # type: ignore[call-arg]
