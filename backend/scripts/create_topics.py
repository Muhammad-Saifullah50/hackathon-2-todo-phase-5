"""Create Kafka/Redpanda topics for local development.

Usage (recommended):
  cd backend
  uv run python scripts/create_topics.py

Environment variables:
  KAFKA_BOOTSTRAP_SERVERS
  TASK_EVENTS_TOPIC, REMINDERS_TOPIC, TASK_UPDATES_TOPIC, AUDIT_LOGS_TOPIC
"""

from __future__ import annotations

import asyncio

from aiokafka.admin import AIOKafkaAdminClient, NewTopic

from src.core.kafka_config import kafka_settings


async def create_topics() -> None:
    admin = AIOKafkaAdminClient(
        bootstrap_servers=kafka_settings.KAFKA_BOOTSTRAP_SERVERS,
        security_protocol=kafka_settings.KAFKA_SECURITY_PROTOCOL,
        sasl_mechanism=kafka_settings.KAFKA_SASL_MECHANISM,
        sasl_plain_username=kafka_settings.KAFKA_SASL_USERNAME,
        sasl_plain_password=kafka_settings.KAFKA_SASL_PASSWORD,
    )

    await admin.start()
    try:
        topics = [
            NewTopic(name=kafka_settings.TASK_EVENTS_TOPIC, num_partitions=3, replication_factor=1),
            NewTopic(name=kafka_settings.RECURRING_TASKS_TOPIC, num_partitions=3, replication_factor=1),
            NewTopic(name=kafka_settings.REMINDERS_TOPIC, num_partitions=3, replication_factor=1),
            NewTopic(name=kafka_settings.DLQ_TOPIC, num_partitions=3, replication_factor=1),
            NewTopic(name=kafka_settings.TASK_UPDATES_TOPIC, num_partitions=3, replication_factor=1),
            NewTopic(name=kafka_settings.AUDIT_LOGS_TOPIC, num_partitions=3, replication_factor=1),
        ]

        await admin.create_topics(new_topics=topics, validate_only=False)
    finally:
        await admin.close()


def main() -> None:
    asyncio.run(create_topics())


if __name__ == "__main__":
    main()
