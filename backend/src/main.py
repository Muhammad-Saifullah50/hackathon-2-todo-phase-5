"""Main entry point for the TodoMore API application with Dapr integration.

Note: MCP server is deployed separately at a different URL.
The chat server connects to the external MCP server URL.
"""

from collections.abc import AsyncGenerator
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from slowapi import Limiter, _rate_limit_exceeded_handler

from src.core.events_middleware import EventCorrelationMiddleware
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from src.api.routes import (
    health,
    recurring,
    search,
    subtasks,
    tags,
    tasks,
    templates,
    user,
    ws,
    conversations,
)
from src.api.routes.chatkit import router as chatkit_router
from src.config import settings
from src.core import setup_logging
from src.core.config_loader import initialize_secure_config
from src.core.exceptions import (
    general_exception_handler,
    http_exception_handler,
    validation_exception_handler,
)

# Initialize logging
setup_logging(level=settings.LOG_LEVEL, json_logs=False)

# Initialize rate limiter
limiter = Limiter(key_func=get_remote_address)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Lifespan events for the application.

    Handles startup and shutdown logic.
    """
    # Startup: Load secure configuration from Dapr secrets
    import logging

    logger = logging.getLogger("uvicorn.error")

    try:
        await initialize_secure_config()
        logger.info("Secure configuration loaded from Dapr secrets")
    except Exception as e:
        logger.error(f"Error loading secure configuration: {e}")
        # Don't raise the exception - allow the app to start with env vars or defaults
        # The app can function with environment variables instead of Dapr secrets
        logger.info("Continuing with environment variables or default settings")

    # Startup: Database connection check
    from src.database import check_db_connection

    if await check_db_connection():
        logger.info("Database connection verified successfully.")
    else:
        logger.error("Failed to connect to the database on startup.")

    # Startup: Dapr pub/sub components
    try:
        from src.services.task_event_subscriber import task_event_subscriber_service

        # Setup Dapr subscription for task events
        task_event_subscriber_service.setup_dapr_subscription()
        logger.info("Dapr task event subscription configured")
    except Exception as e:
        logger.warning(f"Dapr subscription setup failed: {e}")

    # Startup: Kafka producer (optional - may be replaced by Dapr pub/sub)
    from src.core.events import EventProducer

    producer = EventProducer(client_id="todomore-backend")
    try:
        await producer.start()
        app.state.event_producer = producer
        logger.info("Kafka producer started")
    except Exception as e:  # noqa: BLE001
        # Allow running without Kafka during development
        app.state.event_producer = None
        logger.warning(f"Kafka producer unavailable: {e}")
        # Stop the producer even if start failed to ensure cleanup
        try:
            await producer.stop()
        except:
            pass  # Ignore errors during cleanup

    # Startup: recurring task consumer (optional)
    if app.state.event_producer is not None:
        try:
            from src.services.recurring_events import build_recurring_consumer, handle_recurring_event

            from src.db.session import session_manager

            consumer = build_recurring_consumer(session_manager)

            async def _run() -> None:
                async with session_manager.session() as db:
                    await consumer.start()
                    try:
                        await consumer.run(lambda evt: handle_recurring_event(db, evt))
                    finally:
                        await consumer.stop()

            app.state.recurring_consumer_task = asyncio.create_task(_run())
            logger.info("Recurring task consumer started")
        except Exception as e:  # noqa: BLE001
            app.state.recurring_consumer_task = None
            logger.warning(f"Recurring consumer unavailable: {e}")

    # Startup: reminder/notification consumer (optional)
    if app.state.event_producer is not None:
        try:
            from src.services.notification_service import NotificationService, build_reminder_consumer

            from src.db.session import session_manager

            reminder_consumer = build_reminder_consumer()

            async def _run_reminders() -> None:
                async with session_manager.session() as db:
                    service = NotificationService(db, producer=app.state.event_producer)
                    await reminder_consumer.start()
                    try:
                        await reminder_consumer.run(lambda evt: service.deliver(evt))
                    finally:
                        await reminder_consumer.stop()

            app.state.reminder_consumer_task = asyncio.create_task(_run_reminders())
            logger.info("Reminder consumer started")
        except Exception as e:  # noqa: BLE001
            app.state.reminder_consumer_task = None
            logger.warning(f"Reminder consumer unavailable: {e}")

    # Startup: websocket sync consumer (optional)
    if app.state.event_producer is not None:
        try:
            from src.services.sync_events import build_sync_consumer, handle_sync_event

            sync_consumer = build_sync_consumer()

            async def _run_sync() -> None:
                await sync_consumer.start()
                try:
                    await sync_consumer.run(
                        lambda evt: handle_sync_event(app.state.websocket_service, evt)
                    )
                finally:
                    await sync_consumer.stop()

            app.state.sync_consumer_task = asyncio.create_task(_run_sync())
            logger.info("WebSocket sync consumer started")
        except Exception as e:  # noqa: BLE001
            app.state.sync_consumer_task = None
            logger.warning(f"WebSocket sync consumer unavailable: {e}")

    # Startup: audit consumer (optional)
    if app.state.event_producer is not None:
        try:
            from src.services.audit_service import AuditService, build_audit_consumer
            from src.db.session import session_manager

            audit_consumer = build_audit_consumer()

            async def _run_audit() -> None:
                async with session_manager.session() as db:
                    service = AuditService(db)
                    await audit_consumer.start()
                    try:
                        await audit_consumer.run(lambda evt: service.record(evt))
                    finally:
                        await audit_consumer.stop()

            app.state.audit_consumer_task = asyncio.create_task(_run_audit())
            logger.info("Audit consumer started")
        except Exception as e:  # noqa: BLE001
            app.state.audit_consumer_task = None
            logger.warning(f"Audit consumer unavailable: {e}")

    yield

    # Shutdown: Clean up resources
    # Cancel consumer tasks and wait for them to finish gracefully
    tasks_to_cancel = []

    reminder_task = getattr(app.state, "reminder_consumer_task", None)
    if reminder_task is not None:
        reminder_task.cancel()
        tasks_to_cancel.append(reminder_task)

    recurring_task = getattr(app.state, "recurring_consumer_task", None)
    if recurring_task is not None:
        recurring_task.cancel()
        tasks_to_cancel.append(recurring_task)

    audit_task = getattr(app.state, "audit_consumer_task", None)
    if audit_task is not None:
        audit_task.cancel()
        tasks_to_cancel.append(audit_task)

    sync_task = getattr(app.state, "sync_consumer_task", None)
    if sync_task is not None:
        sync_task.cancel()
        tasks_to_cancel.append(sync_task)

    # Wait for tasks to finish gracefully with timeout
    if tasks_to_cancel:
        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks_to_cancel, return_exceptions=True),
                timeout=3.0  # 3 second timeout for graceful shutdown
            )
        except asyncio.TimeoutError:
            logger = logging.getLogger("uvicorn.error")
            logger.warning("Some consumer tasks did not finish gracefully within timeout")

    app.state.reminder_consumer_task = None
    app.state.sync_consumer_task = None
    app.state.audit_consumer_task = None
    app.state.recurring_consumer_task = None

    producer = getattr(app.state, "event_producer", None)
    if producer is not None:
        await producer.stop()
        logger.info("Kafka producer stopped")

    app.state.event_producer = None
    app.state.recurring_consumer_task = None


app = FastAPI(
    title="TodoMore API",
    version="1.0.0",
    description="FastAPI backend for TodoMore application with Dapr integration",
    lifespan=lifespan,
)

# WebSocket connection manager
from src.services.websocket_service import WebSocketService

app.state.websocket_service = WebSocketService()

# Attach rate limiter to app
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Register global exception handlers for standardized error responses
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(Exception, general_exception_handler)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Ensure request_id exists for event correlation
app.add_middleware(EventCorrelationMiddleware)

# Register routers
app.include_router(health.router, prefix="/health", tags=["health"])
app.include_router(user.router, prefix="/api/v1", tags=["users"])
app.include_router(conversations.router)  # Dapr state management for conversations
app.include_router(tasks.router)
app.include_router(subtasks.router)
app.include_router(search.router)
app.include_router(tags.router)
app.include_router(recurring.router, prefix="/api/v1")
app.include_router(templates.router, prefix="/api/v1")
app.include_router(chatkit_router)  # ChatKit integration endpoint
app.include_router(ws.router)

# Add metrics endpoint
@app.get("/metrics")
async def get_metrics():
    """Prometheus metrics endpoint for monitoring event system performance."""
    from src.core.metrics import get_metrics
    return Response(content=get_metrics(), media_type="text/plain")


# Note: MCP server is deployed separately
# The chat server uses settings.MCP_SERVER_URL to connect to the external MCP server


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("src.main:app", host="0.0.0.0", port=9000, reload=True)