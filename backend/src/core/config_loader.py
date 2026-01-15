"""Secure Configuration Loader using Dapr secrets management."""

import logging
from typing import Optional

logger = logging.getLogger(__name__)


def validate_settings() -> bool:
    """Validate that required settings are properly configured.

    Returns:
        True if all required settings are valid, False otherwise
    """
    from src.config import settings

    errors = []

    # Validate required settings
    if not settings.DATABASE_URL:
        errors.append("DATABASE_URL is required")

    if not settings.JWT_SECRET_KEY:
        errors.append("JWT_SECRET_KEY is required")

    if errors:
        for error in errors:
            logger.error(error)
        return False

    logger.info("All required settings are valid")
    return True


async def initialize_secure_config():
    """Initialize the secure configuration by loading secrets from Dapr."""
    # Import here to avoid circular import issues
    from src.config import settings
    await settings.load_secrets_securely()

    if not validate_settings():
        raise ValueError("Configuration validation failed")


def get_settings():
    """Get the application settings instance.

    Returns:
        Settings instance with loaded configuration
    """
    from src.config import settings
    return settings