"""Test suite for secure credential management.

This module tests the secret service, API key management,
secret rotation, access control, and audit logging services.
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timedelta

from dapr.clients.exceptions import DaprInternalError
from fastapi import HTTPException

from src.services.secret_service import SecretService
from src.services.api_key_service import ApiKeyService
from src.services.secret_rotation_service import SecretRotationService
from src.services.secret_access_control import SecretAccessControlService, Permission, Role
from src.services.secret_audit_service import SecretAuditService, AuditAction, AuditResult
from src.services.dapr_client import DaprServiceClient


class TestSecretService:
    """Test cases for SecretService."""

    @pytest.fixture
    def mock_dapr_client(self):
        """Create a mock Dapr client."""
        client = AsyncMock()
        return client

    @pytest.fixture
    def secret_service(self, mock_dapr_client):
        """Create secret service with mock client."""
        return SecretService(dapr_client=mock_dapr_client)

    @pytest.mark.asyncio
    async def test_get_secret_success(self, secret_service, mock_dapr_client):
        """Test successful secret retrieval."""
        # Arrange
        secret_key = "test-secret"
        secret_value = "test-value-123"
        mock_dapr_client.get_secret.return_value = secret_value

        # Act
        result = await secret_service.get_secret(
            store_name="local-secret-store",
            key=secret_key
        )

        # Assert
        assert result == secret_value
        mock_dapr_client.get_secret.assert_called_once_with(
            store_name="local-secret-store",
            key=secret_key
        )

    @pytest.mark.asyncio
    async def test_get_secret_not_found(self, secret_service, mock_dapr_client):
        """Test secret retrieval when not found."""
        # Arrange
        mock_dapr_client.get_secret.return_value = None

        # Act
        result = await secret_service.get_secret(
            store_name="local-secret-store",
            key="non-existent"
        )

        # Assert
        assert result is None

    @pytest.mark.asyncio
    async def test_get_database_credentials(self, secret_service, mock_dapr_client):
        """Test database credentials retrieval."""
        # Arrange
        mock_dapr_client.get_state.return_value = {
            "connection_string": "postgresql://user:pass@localhost:5432/db"
        }

        # Act
        result = await secret_service.get_database_credentials()

        # Assert
        assert "connection_string" in result
        assert result["connection_string"] == "postgresql://user:pass@localhost:5432/db"


class TestApiKeyService:
    """Test cases for ApiKeyService."""

    @pytest.fixture
    def mock_dapr_client(self):
        """Create a mock Dapr client."""
        return AsyncMock()

    @pytest.fixture
    def api_key_service(self, mock_dapr_client):
        """Create API key service with mock client."""
        return ApiKeyService(dapr_client=mock_dapr_client)

    @pytest.mark.asyncio
    async def test_store_api_key_success(self, api_key_service, mock_dapr_client):
        """Test successful API key storage."""
        # Arrange
        mock_dapr_client.save_state.return_value = True

        # Act
        key_id = await api_key_service.store_api_key(
            service_name="openai",
            api_key="sk-test-123",
            key_type="default",
            description="Test API key"
        )

        # Assert
        assert key_id is not None
        assert isinstance(key_id, str)
        mock_dapr_client.save_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_api_key(self, api_key_service, mock_dapr_client):
        """Test API key retrieval."""
        # Arrange
        mock_dapr_client.get_state.return_value = {
            "service_name": "openai",
            "key_id": "openai-key-1",
            "api_key": "sk-test-456",
            "version": "v1.0",
        }

        # Act
        result = await api_key_service.get_api_key("openai", "openai-key-1")

        # Assert
        assert result is not None
        assert result["service_name"] == "openai"
        # API key should not be in safe response
        assert "api_key" not in result

    @pytest.mark.asyncio
    async def test_rotate_api_key(self, api_key_service, mock_dapr_client):
        """Test API key rotation."""
        # Arrange
        mock_dapr_client.get_state.side_effect = [
            {
                "service_name": "openai",
                "key_id": "openai-key-1",
                "api_key": "sk-old-123",
                "version": "v1.0",
            },
            True,  # save_state success
            True,  # save_state success for old version
        ]

        # Act
        result = await api_key_service.rotate_api_key(
            service_name="openai",
            key_id="openai-key-1",
            new_api_key="sk-new-456"
        )

        # Assert
        assert result["old_key_id"] == "openai-key-1"
        assert result["new_key_id"] == "openai-key-2"
        assert result["new_version"] == "v1.1"

    @pytest.mark.asyncio
    async def test_rotate_api_key_not_found(self, api_key_service, mock_dapr_client):
        """Test API key rotation when key not found."""
        # Arrange
        mock_dapr_client.get_state.return_value = None

        # Act & Assert
        with pytest.raises(HTTPException) as exc_info:
            await api_key_service.rotate_api_key(
                service_name="openai",
                key_id="non-existent",
                new_api_key="sk-new-456"
            )

        assert exc_info.value.status_code == 404


class TestSecretRotationService:
    """Test cases for SecretRotationService."""

    @pytest.fixture
    def mock_dapr_client(self):
        """Create a mock Dapr client."""
        return AsyncMock()

    @pytest.fixture
    def rotation_service(self, mock_dapr_client):
        """Create rotation service with mock client."""
        return SecretRotationService(dapr_client=mock_dapr_client)

    @pytest.mark.asyncio
    async def test_schedule_rotation(self, rotation_service, mock_dapr_client):
        """Test rotation scheduling."""
        # Arrange
        mock_dapr_client.get_state.return_value = {"schedules": {}, "updated_at": datetime.utcnow().isoformat()}
        mock_dapr_client.save_state.return_value = True

        # Act
        rotation_id = await rotation_service.schedule_rotation(
            secret_key="test-secret",
            rotation_days=30
        )

        # Assert
        assert rotation_id is not None
        assert rotation_id.startswith("rotation-test-secret-")
        mock_dapr_client.save_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_rotate_secret(self, rotation_service, mock_dapr_client):
        """Test secret rotation."""
        # Arrange
        mock_dapr_client.get_state.side_effect = [
            {"value": "old-value"},
            True,  # save new
            True,  # save history
        ]

        # Act
        result = await rotation_service.rotate_secret(
            secret_key="test-secret",
            new_value="new-value",
            preserve_old=True,
            reason="Scheduled rotation"
        )

        # Assert
        assert result["secret_key"] == "test-secret"
        assert result["old_value"] == "old-value"
        assert result["new_value"] == "new-value"


class TestSecretAccessControlService:
    """Test cases for SecretAccessControlService."""

    @pytest.fixture
    def mock_dapr_client(self):
        """Create a mock Dapr client."""
        return AsyncMock()

    @pytest.fixture
    def access_control_service(self, mock_dapr_client):
        """Create access control service with mock client."""
        return SecretAccessControlService(dapr_client=mock_dapr_client)

    @pytest.mark.asyncio
    async def test_grant_access_success(self, access_control_service, mock_dapr_client):
        """Test successful access grant."""
        # Arrange
        mock_dapr_client.get_state.return_value = {"secrets": {}, "updated_at": datetime.utcnow().isoformat()}
        mock_dapr_client.save_state.return_value = True

        # Act
        result = await access_control_service.grant_access(
            secret_key="test-secret",
            user_id="user-123",
            permissions=[Permission.READ],
            granted_by="admin"
        )

        # Assert
        assert result is True
        mock_dapr_client.save_state.assert_called()

    @pytest.mark.asyncio
    async def test_revoke_access(self, access_control_service, mock_dapr_client):
        """Test access revocation."""
        # Arrange
        mock_dapr_client.get_state.return_value = {
            "secrets": {"test-secret": {"permissions": ["read"]}},
            "updated_at": datetime.utcnow().isoformat()
        }
        mock_dapr_client.save_state.return_value = True

        # Act
        result = await access_control_service.revoke_access(
            secret_key="test-secret",
            user_id="user-123",
            revoked_by="admin"
        )

        # Assert
        assert result is True
        mock_dapr_client.save_state.assert_called()


class TestSecretAuditService:
    """Test cases for SecretAuditService."""

    @pytest.fixture
    def mock_dapr_client(self):
        """Create a mock Dapr client."""
        return AsyncMock()

    @pytest.fixture
    def audit_service(self, mock_dapr_client):
        """Create audit service with mock client."""
        return SecretAuditService(dapr_client=mock_dapr_client)

    @pytest.mark.asyncio
    async def test_log_access_success(self, audit_service, mock_dapr_client):
        """Test successful access logging."""
        # Arrange
        mock_dapr_client.get_state.return_value = {"entries": [], "created_at": datetime.utcnow().isoformat()}
        mock_dapr_client.save_state.return_value = True

        # Act
        entry_id = await audit_service.log_access(
            action=AuditAction.RETREIVE,
            secret_key="test-secret",
            user_id="user-123",
            result=AuditResult.SUCCESS
        )

        # Assert
        assert entry_id is not None
        assert entry_id.startswith("audit-")
        mock_dapr_client.save_state.assert_called()

    @pytest.mark.asyncio
    async def test_get_audit_log(self, audit_service, mock_dapr_client):
        """Test audit log retrieval."""
        # Arrange
        entries = [
            {
                "entry_id": "audit-1",
                "timestamp": datetime.utcnow().isoformat(),
                "action": "retrieve",
                "result": "success",
            }
        ]
        mock_dapr_client.get_state.return_value = {"entries": entries}

        # Act
        result = await audit_service.get_audit_log()

        # Assert
        assert len(result) == 1
        assert result[0]["action"] == "retrieve"
