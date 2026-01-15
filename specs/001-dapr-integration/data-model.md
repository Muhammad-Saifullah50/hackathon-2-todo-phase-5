# Data Model: Dapr Integration for Todo App

## Entity: Task Events
**Description**: Represents task lifecycle changes (create, update, delete) that are published and consumed by various services
**Fields**:
- `id` (string): Unique identifier for the event
- `taskId` (string): ID of the associated task
- `eventType` (string): Type of event (created, updated, deleted)
- `payload` (object): Event-specific data containing task information
- `timestamp` (datetime): When the event occurred
- `correlationId` (string): Correlation ID for request tracing
- `userId` (string): ID of the user who triggered the event

**Relationships**:
- Associated with a specific Task entity
- May trigger multiple subscriber services

## Entity: Conversation State
**Description**: Represents the history and context of AI chatbot conversations, stored with user-specific keys
**Fields**:
- `conversationId` (string): Unique identifier for the conversation
- `userId` (string): ID of the user who owns the conversation
- `messages` (array): Array of message objects in the conversation
- `createdAt` (datetime): When the conversation was started
- `updatedAt` (datetime): When the conversation was last updated
- `isActive` (boolean): Whether the conversation is currently active
- `title` (string): Optional title for the conversation

**Message Object Structure**:
- `id` (string): Unique identifier for the message
- `role` (string): Role of the sender (user, assistant)
- `content` (string): Content of the message
- `timestamp` (datetime): When the message was created

## Entity: Scheduled Jobs
**Description**: Represents time-based triggers for reminders and recurring tasks, with specific execution times
**Fields**:
- `jobId` (string): Unique identifier for the job
- `jobType` (string): Type of job (reminder, recurring_task, notification)
- `taskId` (string): Associated task ID (if applicable)
- `userId` (string): ID of the user the job is for
- `scheduledTime` (datetime): When the job should execute
- `executionStatus` (string): Current status (pending, executing, completed, failed)
- `retryCount` (integer): Number of retry attempts made
- `maxRetries` (integer): Maximum number of retries allowed
- `payload` (object): Job-specific data and parameters

## Entity: Application Secrets
**Description**: Represents sensitive configuration data including database credentials, API keys, and encryption keys
**Fields**:
- `secretId` (string): Unique identifier for the secret
- `secretName` (string): Name/key of the secret
- `value` (string): Encrypted value of the secret
- `category` (string): Category/type of secret (database, api_key, encryption)
- `createdAt` (datetime): When the secret was created
- `lastAccessed` (datetime): When the secret was last accessed
- `expiresAt` (datetime): When the secret expires (optional)
- `permissions` (array): List of services/applications that can access this secret

## Entity: Service Identities
**Description**: Represents authenticated service identities using mTLS certificates for secure communication
**Fields**:
- `serviceId` (string): Unique identifier for the service
- `serviceName` (string): Name of the service
- `certificateThumbprint` (string): SHA-256 thumbprint of the service certificate
- `validFrom` (datetime): Certificate validity start time
- `validUntil` (datetime): Certificate expiration time
- `allowedEndpoints` (array): List of endpoints this service can call
- `permissions` (array): List of permissions granted to this service

## Entity: Dapr Components
**Description**: Represents Dapr building blocks configured with production-grade security defaults
**Fields**:
- `componentId` (string): Unique identifier for the component
- `componentType` (string): Type of component (pubsub, state, secret, binding)
- `configuration` (object): Component-specific configuration
- `securitySettings` (object): Security configurations for the component
- `status` (string): Current status (active, inactive, error)
- `createdAt` (datetime): When the component was created
- `lastUpdated` (datetime): When the component was last updated

## Entity: Infrastructure Dependencies
**Description**: Represents all external dependencies that will be migrated to Dapr comprehensively
**Fields**:
- `dependencyId` (string): Unique identifier for the dependency
- `dependencyType` (string): Type of dependency (database, message_queue, cache, external_api)
- `originalConfig` (object): Original configuration before Dapr migration
- `daprConfig` (object): Dapr-specific configuration after migration
- `migrationStatus` (string): Current status of migration (planned, in_progress, completed)
- `createdAt` (datetime): When the dependency was registered
- `migratedAt` (datetime): When the migration was completed

## Entity: Deployment Environments
**Description**: Represents different deployment targets (Docker Compose for dev, Kubernetes for prod)
**Fields**:
- `environmentId` (string): Unique identifier for the environment
- `environmentType` (string): Type of environment (development, staging, production)
- `deploymentTarget` (string): Target platform (docker_compose, kubernetes)
- `configuration` (object): Environment-specific configurations
- `daprConfig` (object): Dapr-specific configurations for this environment
- `createdAt` (datetime): When the environment was created
- `lastDeployed` (datetime): When the environment was last updated

## Entity: Observability Components
**Description**: Represents distributed tracing and monitoring capabilities across all services
**Fields**:
- `traceId` (string): Unique identifier for a trace
- `spanId` (string): Unique identifier for a span within a trace
- `serviceName` (string): Name of the service generating the trace
- `operationName` (string): Name of the operation being traced
- `startTime` (datetime): When the operation started
- `endTime` (datetime): When the operation ended
- `tags` (object): Additional metadata for the trace
- `logs` (array): Array of log messages associated with the trace