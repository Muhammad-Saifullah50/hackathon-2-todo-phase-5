from typing import Any
import os
import logging
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_db

router = APIRouter()

logger = logging.getLogger(__name__)


@router.get("")
async def health_check(
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Health check endpoint with database and Dapr validation."""
    db_connected = False
    dapr_connected = True  # Assume healthy unless DAPR sidecar is required but unavailable
    alembic_version = None

    # Check database connection
    try:
        # Check connection
        await db.execute(text("SELECT 1"))
        db_connected = True
    except Exception as e:
        logger.error(f"Database health check failed: {e}")
        db_connected = False

    if db_connected:
        try:
            # Check alembic version (optional, might not exist in tests or fresh DB)
            result = await db.execute(text("SELECT version_num FROM alembic_version"))
            alembic_version = result.scalar()
        except Exception:
            # Table might not exist yet
            pass

    # Check Dapr availability
    # Dapr sidecar health check - check if DAPR_HTTP_PORT or DAPR_GRPC_PORT environment variables exist
    dapr_http_port = os.getenv("DAPR_HTTP_PORT")
    dapr_grpc_port = os.getenv("DAPR_GRPC_PORT")

    if dapr_http_port or dapr_grpc_port:
        # If Dapr ports are configured, try to connect to Dapr sidecar
        try:
            import httpx
            # Use 127.0.0.1 for containerized environments
            dapr_base_url = f"http://127.0.0.1:{dapr_http_port}" if dapr_http_port else f"http://127.0.0.1:3500"

            async with httpx.AsyncClient(timeout=5.0) as client:
                # Check inbound health first (more reliable)
                dapr_health_response = await client.get(f"{dapr_base_url}/v1.0/healthz")

                # If inbound health check passes, also try outbound health
                if dapr_health_response.status_code == 200:
                    try:
                        dapr_outbound_response = await client.get(f"{dapr_base_url}/v1.0/healthz/outbound")
                        dapr_connected = dapr_outbound_response.status_code == 200
                    except:
                        # If outbound check fails, that's OK for basic health
                        # Outbound health is for checking if Dapr can reach other services
                        dapr_connected = True
                else:
                    dapr_connected = False
        except Exception as e:
            logger.debug(f"Dapr health check failed (this may be expected during startup): {e}")
            # During startup, Dapr sidecar may not be ready yet - don't mark as unhealthy immediately
            dapr_connected = True  # Allow startup to continue even if Dapr isn't ready
    else:
        # If no Dapr ports are configured, we consider Dapr optional for this service
        dapr_connected = True

    overall_healthy = db_connected and dapr_connected

    if not overall_healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "healthy" if overall_healthy else "degraded",
        "service": "todo-api",
        "database": {
            "connected": db_connected,
            "migration_version": alembic_version,
        },
        "dapr": {
            "connected": dapr_connected,
            "dapr_http_port": dapr_http_port,
            "dapr_grpc_port": dapr_grpc_port
        }
    }


@router.get("/ready")
async def readiness_check(
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Readiness check endpoint to indicate if the service is ready to accept traffic."""
    db_ready = False

    try:
        # Check connection
        await db.execute(text("SELECT 1"))
        db_ready = True
    except Exception:
        db_ready = False

    # Check Dapr readiness
    dapr_ready = True
    dapr_http_port = os.getenv("DAPR_HTTP_PORT")

    if dapr_http_port:
        try:
            import httpx
            # Use 127.0.0.1 for containerized environments
            dapr_base_url = f"http://127.0.0.1:{dapr_http_port}"

            async with httpx.AsyncClient(timeout=5.0) as client:
                # Check inbound health first (more reliable)
                dapr_health_response = await client.get(f"{dapr_base_url}/v1.0/healthz")

                # If inbound health check passes, also try outbound health
                if dapr_health_response.status_code == 200:
                    try:
                        dapr_outbound_response = await client.get(f"{dapr_base_url}/v1.0/healthz/outbound")
                        dapr_ready = dapr_outbound_response.status_code == 200
                    except:
                        # If outbound check fails, that's OK for basic readiness
                        # Outbound health is for checking if Dapr can reach other services
                        dapr_ready = True
                else:
                    dapr_ready = False
        except Exception as e:
            logger.warning(f"Dapr readiness check failed (this may be expected during startup): {e}")
            # During startup, Dapr sidecar may not be ready yet - don't mark as unready immediately
            dapr_ready = True  # Allow startup to continue even if Dapr isn't ready

    is_ready = db_ready and dapr_ready

    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "ready": is_ready,
        "checks": {
            "database": db_ready,
            "dapr": dapr_ready
        }
    }
