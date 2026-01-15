# Quickstart: Dapr Integration for Todo App

## Overview
This quickstart guide will help you set up and run the Todo application with Dapr integration. The integration enables event-driven architecture, secure service-to-service communication, and comprehensive infrastructure management using Dapr building blocks.

## Prerequisites

### System Requirements
- Docker and Docker Compose
- Dapr CLI installed
- Python 3.13+ and Node.js 18+ (for development)
- Kubernetes cluster (for production deployment)

### Install Dapr CLI
```bash
# On macOS/Linux
wget -q https://raw.githubusercontent.com/dapr/cli/master/install/install.sh -O - | /bin/bash

# On Windows (PowerShell)
powershell -Command "Invoke-Expression ((New-Object System.Net.WebClient).DownloadString('https://raw.githubusercontent.com/dapr/cli/master/install/install.ps1'))"

# Verify installation
dapr --version
```

## Development Setup (Docker Compose)

### 1. Initialize Dapr Components
First, create the components directory and configure Dapr building blocks:

```bash
mkdir -p components
```

Create the Kafka pub/sub component configuration (`components/kafka-pubsub.yaml`):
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

Create the PostgreSQL state store component (`components/postgres-statestore.yaml`):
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
    value: "host=postgres port=5432 user=dapr password=dapr123 dbname=dapr_test sslmode=disable"
  - name: actorStateStore
    value: "true"
```

Create the secret store component (`components/local-secretstore.yaml`):
```yaml
apiVersion: dapr.io/v1alpha1
kind: Component
metadata:
  name: local-secretstore
spec:
  type: secretstores.local.file
  version: v1
  metadata:
  - name: secretsFile
    value: "/secrets/secrets.json"
  - name: nestedSeparator
    value: ":"
```

### 2. Create Docker Compose File
Create a `docker-compose.yml` file:

```yaml
version: '3.8'

services:
  zookeeper:
    image: confluentinc/cp-zookeeper:latest
    environment:
      ZOOKEEPER_CLIENT_PORT: 2181
      ZOOKEEPER_TICK_TIME: 2000

  kafka:
    image: confluentinc/cp-kafka:latest
    depends_on:
      - zookeeper
    ports:
      - "9092:9092"
    environment:
      KAFKA_BROKER_ID: 1
      KAFKA_ZOOKEEPER_CONNECT: zookeeper:2181
      KAFKA_ADVERTISED_LISTENERS: PLAINTEXT://kafka:9092
      KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR: 1

  postgres:
    image: postgres:16
    environment:
      POSTGRES_DB: dapr_test
      POSTGRES_USER: dapr
      POSTGRES_PASSWORD: dapr123
    ports:
      - "5432:5432"
    volumes:
      - postgres_data:/var/lib/postgresql/data

  task-service:
    build: ./backend
    ports:
      - "8000:8000"
    depends_on:
      - kafka
      - postgres
    environment:
      - DAPR_GRPC_PORT=50001
      - DAPR_HTTP_PORT=3500
    networks:
      - dapr-network

  task-service-dapr:
    image: "daprio/daprd:1.12"
    command: [
      "./daprd",
     "--app-id", "task-service",
     "--app-port", "8000",
     "--resources-path", "/components",
     "--dapr-http-port", "3500",
     "--dapr-grpc-port", "50001"
     ]
    volumes:
        - "./components/:/components"
    depends_on:
      - task-service
    network_mode: "service:task-service"

  frontend:
    build: ./frontend
    ports:
      - "3000:3000"
    depends_on:
      - task-service
    environment:
      - NEXT_PUBLIC_API_URL=http://localhost:8000
    networks:
      - dapr-network

volumes:
  postgres_data:

networks:
  dapr-network:
    driver: bridge
```

### 3. Run the Application
```bash
# Start all services
docker-compose up -d

# Verify Dapr sidecars are running
dapr status -k

# Check application logs
docker-compose logs -f
```

## Python Backend Integration

### 4. Install Dapr SDK
```bash
pip install dapr-sdk
```

### 5. Example Python Code for Dapr Integration
Create a Python service that uses Dapr building blocks:

```python
from dapr.clients import DaprClient
from dapr.ext.grpc import App
import grpc
import json
from flask import Flask, request, jsonify

app = Flask(__name__)

# Dapr pub/sub example
@app.route('/subscribe', methods=['GET'])
def subscribe():
    subscriptions = [{
        'pubsubname': 'kafka-pubsub',
        'topic': 'task-events',
        'route': 'task_events_handler'
    }]
    return jsonify(subscriptions)

@app.route('/task_events_handler', methods=['POST'])
def task_events_handler():
    event_data = request.json
    print(f"Received task event: {event_data}")

    # Process the event
    # Add your business logic here

    return '', 200

# Dapr service invocation example
@app.route('/invoke-service', methods=['POST'])
def invoke_service():
    with DaprClient() as client:
        # Invoke another service using Dapr
        response = client.invoke_method(
            app_id='notification-service',
            method_name='send-notification',
            data=json.dumps({'message': 'Task updated'}),
            content_type='application/json'
        )

        return jsonify({'result': response.text()})

# Dapr state management example
@app.route('/save-task-state', methods=['POST'])
def save_task_state():
    task_data = request.json

    with DaprClient() as client:
        # Save task state using Dapr state management
        client.save_state(
            store_name='postgres-statestore',
            key=f"task-{task_data['id']}",
            value=json.dumps(task_data)
        )

        return jsonify({'status': 'saved'})

@app.route('/get-task-state/<task_id>', methods=['GET'])
def get_task_state(task_id):
    with DaprClient() as client:
        # Get task state using Dapr state management
        state_response = client.get_state(
            store_name='postgres-statestore',
            key=f"task-{task_id}"
        )

        if state_response.data:
            return jsonify(json.loads(state_response.data.decode()))
        else:
            return jsonify({'error': 'Task not found'}), 404

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8000)
```

## Production Setup (Kubernetes)

### 6. Install Dapr on Kubernetes
```bash
# Initialize Dapr in Kubernetes
dapr init -k

# Verify installation
dapr status -k
```

### 7. Deploy to Kubernetes
Create Kubernetes deployment files with Dapr annotations:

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
        dapr.io/sidecar-cpu-limit: "1.0"
        dapr.io/sidecar-cpu-request: "0.2"
        dapr.io/sidecar-memory-limit: "1Gi"
        dapr.io/sidecar-memory-request: "256Mi"
    spec:
      containers:
      - name: task-service
        image: your-registry/task-service:latest
        ports:
        - containerPort: 8000
        env:
        - name: DAPR_GRPC_PORT
          value: "50001"
```

## Configuration Management

### 8. Dapr Configuration for Resiliency
Create a resiliency configuration file (`components/resiliency.yaml`):

```yaml
apiVersion: dapr.io/v1alpha1
kind: Resiliency
metadata:
  name: app-resiliency
spec:
  policies:
    timeouts:
      general: 5s
      largeRequest: 30s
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

  targets:
    apps:
      task-service:
        retry: pubsubRetry
        circuitBreaker: simpleCB
        timeout: general
      notification-service:
        retry: pubsubRetry
        circuitBreaker: simpleCB
        timeout: general
```

### 9. Dapr Security Configuration
Enable mTLS for secure communication:

```yaml
apiVersion: dapr.io/v1alpha1
kind: Configuration
metadata:
  name: app-config
spec:
  mtls:
    enabled: true
    workloadCertTTL: "24h"
    allowedClockSkew: "15m"
  tracing:
    samplingRate: "1"
    zipkin:
      endpointAddress: "http://zipkin.default.svc.cluster.local:9411/api/v2/spans"
```

## Testing the Integration

### 10. Verify Dapr Components
```bash
# Check component statuses
dapr components -k

# Check application statuses
dapr list -k

# Send a test message via pub/sub
curl -X POST http://localhost:3500/v1.0/publish/kafka-pubsub/task-events \
  -H "Content-Type: application/json" \
  -d '{"taskId": "123", "eventType": "created", "timestamp": "2023-01-01T00:00:00Z"}'
```

## Troubleshooting

### Common Issues
1. **Dapr sidecar not starting**: Check that the application is listening on the specified port
2. **Component configuration errors**: Verify component YAML files are properly formatted
3. **Service invocation failures**: Ensure app-ids match between caller and callee
4. **State store connection issues**: Check connection strings and network connectivity

### Useful Commands
```bash
# View Dapr logs
dapr logs <app-id>

# Get detailed status
dapr status -k -w

# Test service invocation
dapr invoke --app-id <target-app-id> --method <method-name> --data <data>
```

This quickstart provides a foundation for developing with Dapr in the Todo application. For production deployments, ensure all security configurations are properly set and secrets are managed appropriately.