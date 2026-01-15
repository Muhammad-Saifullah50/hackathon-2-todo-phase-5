# Dapr Integration Research

## Decision: Dapr Building Blocks Selection
**Rationale**: Selected specific Dapr building blocks based on functional requirements in the spec:
- **Pub/Sub**: For event-driven task notifications (FR-001, FR-006) - Using Kafka as the underlying message broker
- **State Management**: For conversation state persistence (FR-002, FR-007) - Using PostgreSQL as the underlying state store
- **Service Invocation**: For resilient service-to-service communication (FR-003) - With built-in retries and circuit breakers
- **Secrets Management**: For secure credential handling (FR-005) - Using secret stores with proper access controls
- **Resiliency**: For fault tolerance patterns (FR-003) - With configurable retry policies and circuit breakers

## Decision: Infrastructure Components
**Rationale**: Chose supporting infrastructure based on requirements:
- **Kafka**: As the underlying message broker for pub/sub (FR-006) - Configured with SASL authentication and TLS
- **PostgreSQL**: As the underlying state store (FR-007) - Leveraging Dapr's state management API
- **Docker Compose**: For development environment (FR-013) - With Dapr sidecars and component configurations
- **Kubernetes**: For production environment (FR-013) - With Dapr sidecar injection and production-grade configurations

## Decision: Security Implementation
**Rationale**: Implemented security requirements as specified:
- **mTLS**: For service-to-service authentication (FR-011) - Enabled globally with 24-hour certificate TTL
- **Production-grade security defaults**: For Dapr components (FR-012) - Including encrypted communication and access controls
- **Distributed tracing**: For observability (FR-014) - Enabled across all services for request correlation

## Decision: Migration Strategy
**Rationale**: Comprehensive migration approach as required (FR-010):
- **All-in approach**: Rather than gradual migration to ensure consistency
- **Sidecar pattern**: Each service gets a Dapr sidecar for infrastructure concerns
- **Configuration-driven**: Infrastructure changes via Dapr components rather than code changes

## Technical Implementation Details

### Dapr Pub/Sub with Kafka
Based on the research, the Kafka pub/sub component configuration will include:
- Brokers configuration with proper authentication (SASL/PLAINTEXT or SASL/SSL)
- Consumer group settings for proper message distribution
- Message handling configurations with retry intervals
- Schema registry integration for Avro serialization if needed

Example Kafka component configuration:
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
    value: "dapr-kafka.myapp.svc.cluster.local:9092"
  - name: consumerGroup
    value: "{namespace}"
  - name: authType
    value: "password"
  - name: saslUsername
    value: "adminuser"
  - name: saslPassword
    secretKeyRef:
      name: kafka-secrets
      key: saslPasswordSecret
  - name: saslMechanism
    value: "SHA-512"
  - name: maxMessageBytes
    value: 1024
  - name: consumeRetryInterval
    value: "200ms"
  - name: heartbeatInterval
    value: "5s"
  - name: sessionTimeout
    value: "15s"
```

### Dapr State Management with PostgreSQL
The state management component will leverage PostgreSQL as the underlying store:
- Using Dapr's state management API for consistent operations
- Supporting transactions for complex state updates
- Using ETags for optimistic concurrency control

### Dapr Service Invocation with Resilience
Service invocation will include built-in resilience patterns:
- Automatic retries with configurable backoff strategies (constant or exponential)
- Circuit breaker patterns to prevent cascading failures
- Timeout configurations for request handling

Example resiliency configuration:
```yaml
apiVersion: dapr.io/v1alpha1
kind: Resiliency
metadata:
  name: myresiliency
scopes:
  - todo-app

spec:
  policies:
    timeouts:
      general: 5s
      important: 60s
    retries:
      retryForever:
        policy: constant
        maxInterval: 5s
        maxRetries: -1
    circuitBreakers:
      simpleCB:
        maxRequests: 1
        timeout: 5s
        trip: consecutiveFailures >= 5

  targets:
    apps:
      task-service:
        retry: retryForever
        circuitBreaker: simpleCB
```

### Dapr Security Configuration
Security will be implemented with:
- mTLS enabled globally for service-to-service communication
- Certificate rotation with 24-hour TTL
- Proper secret management for credentials
- Production-grade security defaults

Example mTLS configuration:
```yaml
apiVersion: dapr.io/v1alpha1
kind: Configuration
metadata:
  name: daprsystem
  namespace: dapr-system
spec:
  mtls:
    enabled: true
    workloadCertTTL: "24h"
    allowedClockSkew: "15m"
```

## Deployment Strategies

### Development (Docker Compose)
- Dapr sidecars running alongside application containers
- Component configurations mounted as volumes
- Placement service for actor support if needed
- Local development with full Dapr feature set

Example Docker Compose setup:
```yaml
services:
  task-service:
    build: ./backend
    ports:
      - "8000:8000"
    depends_on:
      - redis
      - placement
    networks:
      - dapr-network
  task-service-dapr:
    image: "daprio/daprd:edge"
    command: [
      "./daprd",
     "--app-id", "task-service",
     "--app-port", "8000",
     "--resources-path", "./components",
     "--enable-mtls",
     "--sentry-address", "sentry:50001"
     ]
    volumes:
        - "./components/:/components"
    depends_on:
      - task-service
    network_mode: "service:task-service"

  placement:
    image: "daprio/placement"
    command: ["./placement", "--port", "50006"]
    ports:
      - "50006:50006"

networks:
  dapr-network: null
```

### Production (Kubernetes)
- Dapr sidecar injection via annotations
- Production-grade security configurations
- Proper resource limits and monitoring
- Auto-scaling capabilities

Example Kubernetes deployment:
```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: task-service
  namespace: default
spec:
  replicas: 3
  selector:
    matchLabels:
      app: task-service
  template:
    metadata:
      labels:
        app: task-service
      annotations:
        dapr.io/enabled: "true"
        dapr.io/app-id: "task-service"
        dapr.io/app-port: "8000"
        dapr.io/config: "app-config"
        dapr.io/sidecar-cpu-limit: "0.5"
        dapr.io/sidecar-cpu-request: "0.2"
        dapr.io/sidecar-memory-limit: "512Mi"
        dapr.io/sidecar-memory-request: "256Mi"
    spec:
      containers:
      - name: task-service
        image: my-company/task-service:latest
        ports:
        - containerPort: 8000
```

## Best Practices for Dapr Integration

### Service Communication
- Use Dapr service invocation for all inter-service communication
- Leverage built-in retry policies and circuit breakers
- Implement proper error handling for transient failures
- Use application-specific error responses

### State Management
- Use appropriate consistency levels (strong/eventual) based on use case
- Implement proper state transaction handling when needed
- Use ETags for optimistic concurrency control
- Consider state partitioning for scalability

### Pub/Sub Implementation
- Design clear event schemas for interoperability
- Implement dead letter queues for failed message handling
- Use appropriate delivery guarantees (at-least-once vs exactly-once)
- Consider event versioning for backward compatibility

### Security
- Enable mTLS between all Dapr sidecars
- Use secrets management for all sensitive configuration
- Implement proper access controls for Dapr APIs
- Regularly rotate certificates and secrets

### Observability
- Enable distributed tracing across all services
- Monitor Dapr sidecar health and performance
- Track custom business metrics alongside Dapr metrics
- Implement proper logging correlation

### Development & Deployment
- Use Dapr CLI for local development
- Implement proper configuration management for different environments
- Use Dapr components definitions for infrastructure as code
- Implement blue-green deployment strategies for zero-downtime updates