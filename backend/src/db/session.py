
import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from src.config import settings
from src.services.secret_service import secret_service

logger = logging.getLogger(__name__)


class DatabaseSessionManager:
    def __init__(self, host: str = None, engine_kwargs: dict = {}):
        """Initialize database session manager.

        Args:
            host: Optional database connection URL. If not provided, will try to retrieve from Dapr secrets.
            engine_kwargs: Additional engine configuration kwargs.
        """
        if host is None:
            # Try to get database URL from Dapr secrets first
            db_creds = self._get_database_url_from_secrets()
            if db_creds:
                host = db_creds
                logger.info("Using database URL from Dapr secrets")
            else:
                host = settings.DATABASE_URL
                logger.warning("Using DATABASE_URL from settings (Dapr secrets not available)")

        self._engine = create_async_engine(host, **engine_kwargs)
        self._sessionmaker = async_sessionmaker(
            bind=self._engine, expire_on_commit=False, class_=AsyncSession
        )

    @staticmethod
    def _get_database_url_from_secrets() -> str | None:
        """Get database URL from Dapr secret store.

        This is a synchronous wrapper since we need the URL before creating the async engine.
        In a real implementation, this would be properly async.
        """
        try:
            import asyncio
            import concurrent.futures
            import threading

            # Check if we're in the main thread and no loop is running yet
            if threading.current_thread() == threading.main_thread():
                try:
                    loop = asyncio.get_running_loop()
                    # If we get here, a loop is already running
                    logger.debug("Event loop already running, skipping Dapr secrets retrieval during initialization")
                    return None
                except RuntimeError:
                    # No loop running, safe to run the async function
                    pass

            # Create a temporary event loop to fetch the secrets
            temp_loop = asyncio.new_event_loop()
            try:
                db_creds = temp_loop.run_until_complete(
                    secret_service.get_database_credentials()
                )
                connection_string = db_creds.get("connection_string")
                if connection_string:
                    logger.info("Successfully retrieved database URL from Dapr secrets")
                    return connection_string
            finally:
                temp_loop.close()
        except Exception as e:
            logger.warning(f"Failed to get database URL from Dapr secrets: {e}")
        return None

    async def close(self):
        if self._engine is None:
            raise Exception("DatabaseSessionManager is not initialized")
        await self._engine.dispose()

        self._engine = None
        self._sessionmaker = None

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[AsyncConnection]:
        if self._engine is None:
            raise Exception("DatabaseSessionManager is not initialized")

        retries = 5 if settings.ENVIRONMENT == "production" else 0
        last_exception = None

        for attempt in range(retries + 1):
            try:
                async with self._engine.begin() as connection:
                    yield connection
                return
            except Exception as e:
                last_exception = e
                if attempt < retries:
                    wait_time = 2**attempt
                    logger.warning(
                        f"Database connection attempt {attempt + 1} failed. "
                        f"Retrying in {wait_time}s... Error: {e}"
                    )
                    await asyncio.sleep(wait_time)
                else:
                    logger.error(f"All {retries + 1} database connection attempts failed.")

        if last_exception:
            raise last_exception

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        if self._sessionmaker is None:
            raise Exception("DatabaseSessionManager is not initialized")

        session = self._sessionmaker()
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


def _get_engine_kwargs() -> dict:
    """Get engine kwargs based on database URL and environment."""
    # SQLite doesn't support connection pooling
    if settings.DATABASE_URL and settings.DATABASE_URL.startswith("sqlite"):
        return {"echo": settings.LOG_LEVEL == "DEBUG"}

    # Serverless/Vercel-friendly settings
    # - pool_pre_ping: validates connection before use (fixes "connection is closed")
    # - pool_recycle: lower value for serverless (300s instead of 3600s)
    # - pool_size=0: let pool manage connections dynamically
    # - max_overflow=0: no overflow connections in serverless
    return {
        "pool_size": 0,
        "max_overflow": 0,
        "pool_pre_ping": True,
        "pool_recycle": 300,
        "echo": settings.LOG_LEVEL == "DEBUG",
    }


# Initialize session manager (will try to get DB URL from Dapr secrets)
session_manager = DatabaseSessionManager(
    engine_kwargs=_get_engine_kwargs(),
)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with session_manager.session() as session:
        yield session
