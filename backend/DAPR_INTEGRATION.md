# Dapr Integration for TodoMore Application

This document outlines the Dapr (Distributed Application Runtime) integration for the TodoMore application, enabling event-driven architecture, secure service-to-service communication, and comprehensive infrastructure management.

## Overview

The Dapr integration leverages Dapr's building blocks to provide:
- **Pub/Sub**: For event-driven task notifications
- **State Management**: For conversation state persistence
- **Service Invocation**: For resilient service-to-service communication
- **Secrets Management**: For secure credential handling
- **Resiliency**: For fault tolerance patterns

## Architecture

### Dapr Building Blocks

#### 1. Pub/Sub for Task Events
- Uses Kafka as the underlying message broker
- Handles task lifecycle events (created, updated, deleted)
- Enables real-time notifications across services
- Supports dead letter queue for failed events

#### 2. State Management for Conversations
- Uses PostgreSQL as the underlying state store
- Manages AI chatbot conversation history
- Supports ETags for optimistic concurrency control
- Enables conversation state partitioning for scalability

#### 3. Service Invocation with Resilience
- Implements retry policies with exponential backoff
- Uses circuit breaker patterns to prevent cascading failures
- Provides timeout configurations for request handling
- Supports bulkhead isolation patterns

#### 4. Secrets Management
- Securely stores and retrieves API keys and database credentials
- Uses Dapr's secret store API for access
- Supports secret rotation mechanisms
- Implements access controls for secrets

## Components

### Dapr Configuration

#### Kafka Pub/Sub Component
Located at `backend/components/kafka-pubsub.yaml`:
```yaml
apiVersion: dapr.io/v1alpha1
kind: Component
metadata:
  name: kafka-pubsub
spec:
  type: pubsub.kafka
  version: v1
  metadata:
  - name: brokers
    value: "kafka:9092"
  - name: consumerGroup
    value: "dapr-consumer-group"
  - name: authType
    value: "none"
```

#### PostgreSQL State Store Component
Located at `backend/components/postgres-statestore.yaml`:
```yaml
apiVersion: dapr.io/v1alpha1
kind: Component
metadata:
  name: postgres-statestore
spec:
  type: state.postgresql
  version: v1
  metadata:
  - name: connectionString
    value: "host=localhost user=postgres password=postgres dbname=dapr_state sslmode=disable"
  - name: actorStateStore
    value: "true"
```

#### Secret Store Component
Located at `backend/components/secretstore.yaml`:
```yaml
apiVersion: dapr.io/v1alpha1
kind: Component
metadata:
  name: local-secret-store
spec:
  type: secretstores.local.file
  version: v1
  metadata:
  - name: secretsFile
    value: "/secrets/secrets.json"
```

#### Resiliency Configuration
Located at `backend/components/resiliency.yaml`:
```yaml
apiVersion: dapr.io/v1alpha1
kind: Resiliency
metadata:
  name: app-resiliency
spec:
  policies:
    timeouts:
      general: 5s
      important: 60s
    retries:
      pubsubRetry:
        policy: exponential
        duration: 5s
        maxRetries: 3
    circuitBreakers:
      simpleCB:
        maxRequests: 1
        timeout: 30s
        trip: consecutiveFailures >= 5
```

## Services

### Task Event Publisher Service
Located at `src/services/task_event_publisher.py`

Handles publishing of task events via Dapr pub/sub:
- `publish_task_event()` - Publishes a task event
- `publish_task_created_event()` - Publishes task created event
- `publish_task_updated_event()` - Publishes task updated event
- `publish_task_deleted_event()` - Publishes task deleted event

### Task Event Subscriber Service
Located at `src/services/task_event_subscriber.py`

Handles subscription to task events from Dapr pub/sub:
- `register_event_handler()` - Registers event handlers
- `handle_task_event()` - Processes incoming task events
- `setup_dapr_subscription()` - Sets up Dapr pub/sub subscription

### Conversation State Manager Service
Located at `src/services/conversation_state_manager.py`

Manages conversation state using Dapr state management:
- `create_conversation()` - Creates a new conversation
- `get_conversation()` - Retrieves a conversation
- `add_message_to_conversation()` - Adds a message to conversation
- `update_conversation_title()` - Updates conversation title
- `deactivate_conversation()` - Deactivates a conversation
- `delete_conversation()` - Deletes a conversation

### Secret Service
Located at `src/services/secret_service.py`

Manages secrets using Dapr secrets management:
- `get_secret()` - Retrieves a secret
- `get_multiple_secrets()` - Retrieves multiple secrets
- `validate_secret_access()` - Validates secret access permissions
- `get_database_credentials()` - Retrieves database credentials
- `get_api_key()` - Retrieves an API key

### Dapr Client Service
Located at `src/services/dapr_client.py`

Provides a unified interface for Dapr building blocks:
- `invoke_service()` - Invokes another service via Dapr
- `save_state()` - Saves state using Dapr state management
- `get_state()` - Gets state using Dapr state management
- `delete_state()` - Deletes state using Dapr state management
- `get_secret()` - Retrieves a secret from Dapr
- `publish_event()` - Publishes an event via Dapr pub/sub

## Configuration

### Secure Configuration Loader
Located at `src/core/config_loader.py`

Loads application configuration securely from Dapr secrets where possible:
- Loads database credentials from Dapr secrets
- Loads JWT secret from Dapr secrets
- Loads other sensitive configuration values from Dapr secrets
- Falls back to environment variables or defaults when Dapr secrets are unavailable

## Health Checks

### Dapr Health Endpoints
Located at `src/api/routes/health.py`

Includes health checks for both the application and Dapr sidecar:
- `/health` - General health check with database and Dapr validation
- `/ready` - Readiness check indicating if the service is ready to accept traffic

## Deployment

### Development Environment
- Uses Docker Compose with Dapr sidecars
- Includes Kafka, PostgreSQL, and Dapr placement service
- Components configured in `backend/components/`

### Production Environment
- Uses Kubernetes with Dapr sidecar injection
- Production-ready security configurations
- Proper resource limits and monitoring

## Security

### mTLS Configuration
- Global mTLS enabled for service-to-service communication
- 24-hour certificate TTL with automatic rotation
- Production-grade security defaults applied to all components

### Secret Management
- All sensitive credentials stored in Dapr secret stores
- No secrets in code or environment variables
- Access controls applied to secret access

## Running the Application

### With Dapr

1. Install Dapr CLI and initialize Dapr:
```bash
dapr init
```

2. Run the application with Dapr:
```bash
cd backend
dapr run --app-id todo-app --app-port 8000 --dapr-http-port 3500 --components-path ./components uvicorn src.main:app --reload
```

### Docker Compose
The application can be run with Docker Compose which includes Dapr sidecars:
```bash
docker-compose up -d
```

## Testing

The Dapr integration includes comprehensive tests for all components, ensuring reliable event-driven communication and state management.

## Monitoring and Observability

Distributed tracing is enabled across all services providing full observability of requests and dependencies. Metrics are available at the `/metrics` endpoint.