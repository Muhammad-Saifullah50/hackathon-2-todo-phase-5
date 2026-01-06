# Quickstart: Event-Driven Architecture with Kafka/Redpanda

## Overview
This guide provides step-by-step instructions to set up and run the event-driven architecture for the todo application with Kafka/Redpanda.

## Prerequisites

### Local Development
- Python 3.13+
- Docker and Docker Compose
- Node.js 20+ (for frontend)
- uv (Python package manager)

### Cloud Deployment (Redpanda)
- Access to Redpanda Cloud account OR Kubernetes cluster
- kubectl (for Kubernetes deployment)

## Local Setup

### 1. Clone and Navigate to Project
```bash
cd /path/to/your/project
```

### 2. Install Backend Dependencies
```bash
cd backend
uv venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
uv pip install -r requirements.txt
```

### 3. Install Frontend Dependencies
```bash
cd ../frontend
npm install
```

### 4. Start Local Kafka/Redpanda with Docker
```bash
# Create a docker-compose file for local development
cat > docker-compose.yml << 'EOF'
version: '3.8'

services:
  redpanda:
    image: docker.redpanda.com/redpandadata/redpanda:v23.2.15
    command:
      - redpanda
      - start
      - --smp
      - '1'
      - --reserve-memory
      - 0M
      - --overprovisioned
      - --node-id
      - '0'
      - --kafka-addr
      - PLAINTEXT://0.0.0.0:29092,OUTSIDE://0.0.0.0:9092
      - --advertise-kafka-addr
      - PLAINTEXT://redpanda:29092,OUTSIDE://localhost:9092
    ports:
      - "9092:9092"
      - "29092:29092"
      - "9644:9644"

  redpanda-console:
    image: docker.redpanda.com/redpandadata/console:v2.3.3
    entrypoint: /bin/sh
    command: -c "echo \"$$CONSOLE_CONFIG_FILE\" > /tmp/config.yml && /app/console serve --config /tmp/config.yml"
    environment:
      CONSOLE_CONFIG_FILE: |
        kafka:
          brokers: ["redpanda:29092"]
    ports:
      - "8080:8080"
    depends_on:
      - redpanda
EOF

# Start Redpanda
docker-compose up -d
```

### 5. Create Required Kafka Topics
```bash
# Wait for Redpanda to be ready
sleep 30

# Create topics
docker-compose exec redpanda rpk topic create task-events --partitions 3
docker-compose exec redpanda rpk topic create reminders --partitions 3
docker-compose exec redpanda rpk topic create task-updates --partitions 3
docker-compose exec redpanda rpk topic create audit-logs --partitions 3
```

### 6. Set Up Environment Variables
```bash
# Backend environment
cat > backend/.env << 'EOF'
KAFKA_BOOTSTRAP_SERVERS=localhost:9092
TASK_EVENTS_TOPIC=task-events
REMINDERS_TOPIC=reminders
TASK_UPDATES_TOPIC=task-updates
AUDIT_LOGS_TOPIC=audit-logs
RECURRING_TASK_CONSUMER_GROUP=recurring-task-service
NOTIFICATION_CONSUMER_GROUP=notification-service
AUDIT_CONSUMER_GROUP=audit-service
WEBSOCKET_CONSUMER_GROUP=websocket-service

# Database
DATABASE_URL=postgresql://todo_user:todo_password@localhost:5432/todo_db

# Other settings
JWT_SECRET=your-super-secret-jwt-key-change-in-production
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
EOF

# Frontend environment
cat > frontend/.env.local << 'EOF'
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_WS_URL=ws://localhost:8000/ws
EOF
```

### 7. Start the Services

#### Terminal 1 - Database and Backend
```bash
# Start PostgreSQL (if not using Docker Compose for DB)
# Or ensure PostgreSQL is running

# Run database migrations
cd backend
source .venv/bin/activate
alembic upgrade head

# Start the backend
uvicorn src.main:app --reload --port 8000
```

#### Terminal 2 - Notification Service
```bash
cd backend
source .venv/bin/activate
python -c "
import asyncio
from src.services.notification_service import NotificationService
from src.core.kafka_config import kafka_settings

async def run_notification_service():
    service = NotificationService()
    await service.start_consuming()

if __name__ == '__main__':
    asyncio.run(run_notification_service())
"
```

#### Terminal 3 - Recurring Task Service
```bash
cd backend
source .venv/bin/activate
python -c "
import asyncio
from src.services.recurring_service import RecurringService
from src.core.kafka_config import kafka_settings

async def run_recurring_service():
    service = RecurringService()
    await service.start_consuming()

if __name__ == '__main__':
    asyncio.run(run_recurring_service())
"
```

#### Terminal 4 - Frontend
```bash
cd frontend
npm run dev
```

## Cloud Deployment with Redpanda

### 1. Sign Up for Redpanda Cloud
- Go to https://redpanda.com/cloud
- Create an account and cluster
- Note down the bootstrap server URL and credentials

### 2. Update Environment Variables
```bash
# Update backend/.env with Redpanda Cloud settings
cat > backend/.env << 'EOF'
KAFKA_BOOTSTRAP_SERVERS=your-cluster.redpanda.com:9092
KAFKA_SECURITY_PROTOCOL=SASL_SSL
KAFKA_SASL_MECHANISM=SCRAM-SHA-256
KAFKA_SASL_USERNAME=your-username
KAFKA_SASL_PASSWORD=your-password
# ... other variables as before
EOF
```

### 3. Deploy Services to Cloud
Use your preferred deployment platform (Render, Railway, AWS, etc.) to deploy the services with the updated configuration.

## Testing the Event-Driven Features

### 1. Test Recurring Tasks
1. Create a recurring task via the API or UI
2. Complete the recurring task
3. Verify that a new instance is automatically created

### 2. Test Notifications
1. Create a task with a due date
2. Wait for the reminder time
3. Verify that a notification is sent

### 3. Test Real-time Sync
1. Update a task from one client
2. Verify that the change appears in real-time on other connected clients

### 4. Test Audit Logging
1. Perform various task operations
2. Check the audit logs to ensure all operations are recorded

## Running Tests

### Backend Tests
```bash
cd backend
source .venv/bin/activate

# Run all tests
pytest

# Run specific test modules
pytest tests/unit/test_kafka_producer.py
pytest tests/integration/test_task_events.py
pytest tests/contract/test_event_schemas.py
```

### Frontend Tests
```bash
cd frontend

# Run unit tests
npm run test

# Run E2E tests
npm run test:e2e
```

## Monitoring and Debugging

### Kafka/Redpanda Console
- Access the Redpanda console at http://localhost:8080
- Monitor topic messages, consumer groups, and cluster health

### Consumer Lag Monitoring
```bash
# Check consumer lag
docker-compose exec redpanda rpk group list
docker-compose exec redpanda rpk group describe <consumer-group-name>
```

### Log Monitoring
- Check backend logs for event processing status
- Monitor database logs for any transaction issues
- Review application logs for errors or warnings

## Troubleshooting

### Common Issues

1. **Kafka Connection Issues**
   - Ensure Redpanda is running: `docker-compose ps`
   - Check network connectivity between services
   - Verify bootstrap server configuration

2. **Event Processing Failures**
   - Check consumer group status
   - Review application logs for error details
   - Verify event schema compatibility

3. **Performance Issues**
   - Monitor consumer lag
   - Check database connection pool
   - Verify sufficient partition count for topics

### Useful Commands

```bash
# List all topics
docker-compose exec redpanda rpk topic list

# Describe a topic
docker-compose exec redpanda rpk topic describe task-events

# Check consumer groups
docker-compose exec redpanda rpk group list

# Produce a test message
docker-compose exec redpanda rpk topic produce task-events

# Consume messages from a topic
docker-compose exec redpanda rpk topic consume task-events -n 5
```