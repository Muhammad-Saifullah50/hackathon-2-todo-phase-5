# Redpanda Setup Guide for TodoMore Application

## Table of Contents
1. [Overview](#overview)
2. [Current Architecture](#current-architecture)
3. [Redpanda Configuration](#redpanda-configuration)
4. [Docker Compose Setup](#docker-compose-setup)
5. [Application Integration](#application-integration)
6. [Running the Application](#running-the-application)
7. [Monitoring and Health Checks](#monitoring-and-health-checks)
8. [Production Considerations](#production-considerations)
9. [Troubleshooting](#troubleshooting)

## Overview

This document provides a comprehensive guide for setting up Redpanda as the event streaming platform for the TodoMore application. The application implements a sophisticated event-driven architecture with multiple services communicating through Kafka-compatible events.

## Current Architecture

The TodoMore application already implements a well-structured event-driven architecture with:

- **Event Producer/Consumer Pattern** with comprehensive error handling
- **Multiple Event Types** for tasks, recurring events, reminders, audit logs, and sync events
- **Dead Letter Queue Support** for failed events
- **Prometheus Metrics** for monitoring event processing
- **WebSocket Integration** for real-time updates
- **Automatic Topic Creation** script

### Event Services

1. **Task Events Service** - Handles task lifecycle events
2. **Recurring Events Service** - Processes recurring task events
3. **Notification Service** - Handles reminder events
4. **Audit Service** - Records audit events
5. **Sync Events Service** - Manages real-time WebSocket updates

## Redpanda Configuration

### Enhanced Kafka Settings

The application uses the following enhanced Kafka/Redpanda configuration:

```python
# backend/src/core/kafka_config.py
class KafkaSettings(BaseSettings):
    """Settings for connecting to Kafka/Redpanda."""

    # Connection
    KAFKA_BOOTSTRAP_SERVERS: str = "localhost:9092"

    # Security settings (for production)
    KAFKA_SECURITY_PROTOCOL: str | None = None
    KAFKA_SASL_MECHANISM: str | None = None
    KAFKA_SASL_USERNAME: str | None = None
    KAFKA_SASL_PASSWORD: str | None = None

    # Producer settings for reliability
    KAFKA_PRODUCER_ACKS: str = "all"
    KAFKA_PRODUCER_RETRIES: int = 3
    KAFKA_PRODUCER_LINGER_MS: int = 5
    KAFKA_PRODUCER_BATCH_SIZE: int = 16384
    KAFKA_PRODUCER_ENABLE_IDEMPOTENCE: bool = True

    # Consumer settings for performance
    KAFKA_CONSUMER_AUTO_OFFSET_RESET: str = "earliest"
    KAFKA_CONSUMER_ENABLE_AUTO_COMMIT: bool = False
    KAFKA_CONSUMER_MAX_POLL_INTERVAL_MS: int = 300000  # 5 minutes
    KAFKA_CONSUMER_SESSION_TIMEOUT_MS: int = 10000
    KAFKA_CONSUMER_HEARTBEAT_INTERVAL_MS: int = 3000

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
```

### Topic Configuration

Each topic has specific retention and cleanup policies:

- **task-events**: 7 days retention, compact and delete cleanup
- **recurring-tasks**: 7 days retention, compact and delete cleanup
- **reminders**: 1 day retention, delete cleanup (shorter for reminders)
- **dead-letter**: 30 days retention, delete cleanup
- **task-updates**: 1 day retention, delete cleanup (real-time updates)
- **audit-logs**: 1 year retention, delete cleanup (compliance)

## Docker Compose Setup

### Enhanced Docker Compose Configuration

```yaml
# docker-compose.yml (enhanced version)
services:
  # Kafka-compatible broker (optional).
  # Enable with: docker compose --profile kafka up
  redpanda:
    image: docker.redpanda.com/redpandadata/redpanda:v23.2.15
    profiles: ["kafka"]
    command:
      - redpanda
      - start
      - --mode
      - dev-container
      - --smp
      - "1"
      - --memory
      - 1G
      - --reserve-memory
      - 0M
      - --overprovisioned
      - --node-id
      - "0"
      - --kafka-addr
      - PLAINTEXT://0.0.0.0:29092,OUTSIDE://0.0.0.0:9092
      - --advertise-kafka-addr
      - PLAINTEXT://redpanda:29092,OUTSIDE://localhost:9092
      - --set
      - redpanda.enable_transactions=true
      - --set
      - redpanda.enable_idempotence=true
      - --set
      - redpanda.auto_create_topics_enabled=true
    ports:
      - "9092:9092" # host access
      - "9644:9644" # admin API
      - "8081:8081" # schema registry
      - "8082:8082" # HTTP proxy
    volumes:
      - redpanda_data:/var/lib/redpanda/data

  # Redpanda Console for monitoring
  redpanda-console:
    image: docker.redpanda.com/redpandadata/console:v2.4.3
    profiles: ["kafka"]
    restart: on-failure
    depends_on:
      - redpanda
    ports:
      - "8080:8080"
    environment:
      CONFIG_FILEPATH: /tmp/config.yml
    command:
      - sh
      - -c
      - echo "redpanda:
  brokers: [\"redpanda:29092\"]
  adminApi:
    enabled: true
    urls: [\"http://redpanda:9644\"]
kafka:
  schemaRegistry:
    enabled: true
    urls: [\"http://redpanda:8081\"]
" > /tmp/config.yml && /app/console

  # Backend API service
  backend:
    build:
      context: ./backend
      dockerfile: Dockerfile
    container_name: todomore-backend
    ports:
      - "9000:9000"
    env_file:
      - ./backend/.env
    environment:
      # Kafka / Redpanda (only works if you start the kafka profile)
      KAFKA_BOOTSTRAP_SERVERS: redpanda:29092
      KAFKA_SECURITY_PROTOCOL: PLAINTEXT
    volumes:
      - ./backend:/app
    depends_on:
      - redpanda
    command: >
      sh -c "
      sleep 10 && # Wait for Redpanda to be ready
      alembic upgrade head &&
      uv run python scripts/create_topics.py && # Create topics after Redpanda is ready
      uvicorn src.main:app --host 0.0.0.0 --port 9000 --reload
      "

volumes:
  redpanda_data:
  frontend_node_modules:
```

## Application Integration

### Event Producer Configuration

The application uses aiokafka for asynchronous event processing with the following configuration:

```python
# Enhanced producer configuration
PRODUCER_CONFIG = {
    "bootstrap_servers": kafka_settings.KAFKA_BOOTSTRAP_SERVERS,
    "acks": kafka_settings.KAFKA_PRODUCER_ACKS,
    "retries": kafka_settings.KAFKA_PRODUCER_RETRIES,
    "linger_ms": kafka_settings.KAFKA_PRODUCER_LINGER_MS,
    "batch_size": kafka_settings.KAFKA_PRODUCER_BATCH_SIZE,
    "enable_idempotence": kafka_settings.KAFKA_PRODUCER_ENABLE_IDEMPOTENCE,
    "security_protocol": kafka_settings.KAFKA_SECURITY_PROTOCOL,
    "sasl_mechanism": kafka_settings.KAFKA_SASL_MECHANISM,
    "sasl_plain_username": kafka_settings.KAFKA_SASL_USERNAME,
    "sasl_plain_password": kafka_settings.KAFKA_SASL_PASSWORD,
}
```

### Event Consumer Configuration

```python
# Enhanced consumer configuration
CONSUMER_CONFIG = {
    "bootstrap_servers": kafka_settings.KAFKA_BOOTSTRAP_SERVERS,
    "auto_offset_reset": kafka_settings.KAFKA_CONSUMER_AUTO_OFFSET_RESET,
    "enable_auto_commit": kafka_settings.KAFKA_CONSUMER_ENABLE_AUTO_COMMIT,
    "max_poll_interval_ms": kafka_settings.KAFKA_CONSUMER_MAX_POLL_INTERVAL_MS,
    "session_timeout_ms": kafka_settings.KAFKA_CONSUMER_SESSION_TIMEOUT_MS,
    "heartbeat_interval_ms": kafka_settings.KAFKA_CONSUMER_HEARTBEAT_INTERVAL_MS,
    "security_protocol": kafka_settings.KAFKA_SECURITY_PROTOCOL,
    "sasl_mechanism": kafka_settings.KAFKA_SASL_MECHANISM,
    "sasl_plain_username": kafka_settings.KAFKA_SASL_USERNAME,
    "sasl_plain_password": kafka_settings.KAFKA_SASL_PASSWORD,
}
```

## Running the Application

### 1. Start Redpanda

```bash
# Start Redpanda and the full stack
docker compose --profile kafka up -d

# Check if services are running
docker compose ps
```

### 2. Verify Redpanda Console

- Access the Redpanda Console at http://localhost:8080
- Monitor topics, consumer groups, and message flow

### 3. Run the Application

```bash
# The application will automatically create topics and connect to Redpanda
# Check logs to confirm everything is working
docker compose logs backend
```

### 4. Create Topics Manually (if needed)

```bash
# Run the topic creation script
cd backend
uv run python scripts/create_topics.py
```

## Monitoring and Health Checks

### Prometheus Metrics

The application exposes Prometheus metrics at `/metrics` endpoint. Monitor these key metrics:

- `event_producer_sent_total` - Total events sent
- `event_producer_failed_total` - Failed events
- `event_consumer_processed_total` - Events processed
- `event_consumer_failed_total` - Failed event processing
- `event_processing_duration_seconds` - Processing time distribution

### Health Check Endpoint

Add a specific health check for the event system:

```python
@app.get("/health/events")
async def health_events():
    """Check the health of the event system."""
    producer = getattr(app.state, "event_producer", None)
    if producer is None:
        return {"status": "warning", "message": "Event producer not available"}

    return {"status": "healthy", "producer_status": "running"}
```

## Production Considerations

### 1. Security Configuration

For production deployment, configure SASL authentication:

```bash
# In your production .env file
KAFKA_SECURITY_PROTOCOL=SASL_SSL
KAFKA_SASL_MECHANISM=SCRAM-SHA-256
KAFKA_SASL_USERNAME=your_username
KAFKA_SASL_PASSWORD=your_password
```

### 2. Scaling Recommendations

- **Partition Counts**: Adjust based on throughput requirements (typically 3-6 partitions per broker)
- **Replication Factor**: Use 3 for production (1 for development)
- **Consumer Groups**: Scale consumers based on processing capacity

### 3. Monitoring Setup

Set up alerts for:

- **Consumer Lag**: Monitor for delayed message processing
- **Topic Backlogs**: Watch for growing message queues
- **Error Rates**: Track failed event processing
- **Resource Utilization**: Monitor CPU and memory usage

### 4. Backup Strategy

- Regular backups of critical topics
- Offsite storage for disaster recovery
- Automated backup verification

### 5. Schema Registry

Consider using Redpanda Schema Registry for event schema evolution and compatibility management.

## Troubleshooting

### Common Issues

1. **Connection Refused**
   - Ensure Redpanda is running on port 9092
   - Check that the application can reach the Redpanda container

2. **Topic Creation Errors**
   - Verify that Redpanda is fully started before creating topics
   - Check permissions and network connectivity

3. **Consumer Lag**
   - Scale up consumer instances
   - Optimize event processing logic
   - Check for processing bottlenecks

4. **Performance Issues**
   - Adjust batch sizes and linger times
   - Tune consumer poll intervals
   - Optimize database operations in event handlers

### Debugging Commands

```bash
# Check Redpanda status
docker exec -it redpanda rpk cluster info

# List topics
docker exec -it redpanda rpk topic list

# Describe a specific topic
docker exec -it redpanda rpk topic describe <topic-name>

# Check consumer groups
docker exec -it redpanda rpk group list

# Monitor logs
docker compose logs redpanda
docker compose logs backend
```

### Useful Redpanda Console URLs

- **Dashboard**: http://localhost:8080
- **Topics**: http://localhost:8080/topics
- **Consumer Groups**: http://localhost:8080/groups
- **Brokers**: http://localhost:8080/brokers

---

This setup integrates seamlessly with your existing event-driven architecture while providing production-ready configurations for reliability and performance.