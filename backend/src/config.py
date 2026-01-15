import os
import logging
from typing import List, Optional
from pydantic import field_validator, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.services.secret_service import secret_service


def _get_mcp_server_url() -> str:
    """Build MCP server URL dynamically based on environment.

    Priority:
    1. MCP_VERCEL_URL (separate MCP deployment)
    2. Localhost if set via MCP_HOST/PORT
    3. Production Vercel URL (Fallback - only if not standalone)

    NOTE: MCP server requires trailing slash (/mcp/)
    """
    # Check for separate MCP server deployment URL
    mcp_url = os.getenv("MCP_VERCEL_URL")
    if mcp_url:
        # Handle if user provides full URL or just domain
        # Standalone MCP server is now mounted at /mcp path with trailing slash
        if mcp_url.startswith("http"):
            return f"{mcp_url.rstrip('/')}/mcp/"
        return f"https://{mcp_url.rstrip('/')}/mcp/"

    # For local development
    host = os.getenv("MCP_HOST", "localhost")
    port = os.getenv("MCP_PORT", "8000")
    if os.getenv("ENVIRONMENT") != "production":
        return f"http://localhost:{port}/mcp/"

    # Fall back to current vercel URL only if not explicitly standalone
    vercel_url = os.getenv("VERCEL_URL")
    if vercel_url and os.getenv("MCP_STANDALONE") != "true":
        return f"https://{vercel_url}/mcp/"

    return f"http://{host}:{port}/mcp/"


def _get_mcp_root_url() -> str:
    """Build MCP root URL dynamically based on environment."""
    # Use direct MCP URL if provided
    mcp_url = os.getenv("MCP_VERCEL_URL")
    if mcp_url:
        if mcp_url.startswith("http"):
            return mcp_url.rstrip("/")
        return f"https://{mcp_url.rstrip('/')}"

    # Fallback to current project Vercel URL
    vercel_url = os.getenv("VERCEL_URL")
    if vercel_url:
        return f"https://{vercel_url}"

    host = os.getenv("MCP_HOST", "localhost")
    port = os.getenv("MCP_PORT", "8000")
    return f"http://{host}:{port}"


def _get_frontend_url() -> str:
    """Build frontend URL dynamically based on environment.

    Priority:
    1. FRONTEND_URL environment variable (explicit override)
    2. VERCEL_URL (production deployment)
    3. Localhost (development fallback)
    """
    # Check for explicit frontend URL
    frontend_url = os.getenv("FRONTEND_URL")
    if frontend_url:
        return frontend_url

    # In production, use Vercel URL
    vercel_url = os.getenv("VERCEL_URL")
    if vercel_url:
        return f"https://{vercel_url}"

    # Development fallback
    return "http://localhost:3000"


def _get_default_cors_origins() -> List[str]:
    """Build CORS origins dynamically based on environment."""
    vercel_url = os.getenv("VERCEL_URL")
    if vercel_url:
        return [f"https://{vercel_url}", "https://*.vercel.app"]
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000")
    return ["http://localhost:3000", frontend_url]


logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    # Database Settings
    DATABASE_URL: str
    DATABASE_POOL_SIZE: int = 20
    DATABASE_POOL_TIMEOUT: int = 30

    # Authentication Settings
    JWT_SECRET_KEY: Optional[str] = None
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    # Dapr Settings
    DAPR_HTTP_PORT: Optional[str] = None
    DAPR_GRPC_PORT: Optional[str] = None

    # External Service URLs
    NOTIFICATION_SERVICE_URL: Optional[str] = None
    SEARCH_SERVICE_URL: Optional[str] = None

    # Other existing settings
    BETTER_AUTH_SECRET: str
    OPENROUTER_API_KEY: str
    GEMINI_API_KEY: str
    CORS_ORIGINS: List[str] = _get_default_cors_origins()
    LOG_LEVEL: str = "INFO"
    ENVIRONMENT: str = "development"
    # Frontend URL for revalidation calls - dynamically computed
    FRONTEND_URL: str = _get_frontend_url()
    # MCP Server Configuration - dynamically computed
    MCP_SERVER_URL: str = _get_mcp_server_url()
    MCP_SERVER_TOKEN: str = "default-mcp-token"
    # Alternative: Use root path (MCP app runs at /mcp internally)
    MCP_SERVER_ROOT_URL: str = _get_mcp_root_url()

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: str | list[str]) -> list[str]:
        if isinstance(v, str) and not v.startswith("["):
            return [i.strip() for i in v.split(",")]
        elif isinstance(v, list):
            return v
        return []

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=True, extra="ignore"
    )

    async def load_secrets_securely(self):
        """Load sensitive configuration values from Dapr secret store."""
        try:
            # Attempt to load database credentials from Dapr secrets
            if not self.DATABASE_URL:
                try:
                    db_creds = await secret_service.get_database_credentials()
                    if "connection_string" in db_creds:
                        self.DATABASE_URL = db_creds["connection_string"]
                        logger.info("Loaded database credentials from Dapr secrets")
                except Exception as e:
                    logger.warning(f"Could not load database credentials from Dapr: {e}")

            # Attempt to load JWT secret from Dapr secrets
            if not self.JWT_SECRET_KEY:
                try:
                    jwt_secret = await secret_service.get_secret("local-secret-store", "jwt-secret")
                    if jwt_secret:
                        self.JWT_SECRET_KEY = jwt_secret
                        logger.info("Loaded JWT secret from Dapr secrets")
                except Exception as e:
                    logger.warning(f"Could not load JWT secret from Dapr: {e}")

            # Attempt to load API keys and other sensitive configs from Dapr secrets
            secrets_to_load = {
                "OPENROUTER_API_KEY": "openrouter-api-key",
                "GEMINI_API_KEY": "gemini-api-key",
                "BETTER_AUTH_SECRET": "better-auth-secret",
                "NOTIFICATION_SERVICE_URL": "notification-service-url",
                "SEARCH_SERVICE_URL": "search-service-url"
            }

            for attr_name, secret_key in secrets_to_load.items():
                if getattr(self, attr_name) is None:
                    try:
                        secret_value = await secret_service.get_secret("local-secret-store", secret_key)
                        if secret_value:
                            setattr(self, attr_name, secret_value)
                            logger.info(f"Loaded {attr_name} from Dapr secrets")
                    except Exception as e:
                        logger.warning(f"Could not load {attr_name} from Dapr: {e}")

        except Exception as e:
            logger.error(f"Error loading secrets from Dapr: {str(e)}")
            # Don't raise exception, let the app continue with env vars or defaults
            # Some settings might be available via environment variables or have defaults


settings = Settings()  # type: ignore[call-arg]