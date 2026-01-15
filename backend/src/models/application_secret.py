"""Application Secret model for Dapr secret management integration."""

from datetime import datetime
from typing import List, Optional
from sqlalchemy import Column, JSON
from sqlmodel import SQLModel, Field
from enum import Enum


class SecretCategory(str, Enum):
    """Enumeration of possible secret categories."""
    DATABASE = "database"
    API_KEY = "api_key"
    ENCRYPTION = "encryption"
    AUTHENTICATION = "authentication"
    EXTERNAL_SERVICE = "external_service"


class ApplicationSecretBase(SQLModel):
    """Base model for application secrets."""
    secret_name: str = Field(description="Name/key of the secret")
    category: SecretCategory = Field(description="Category/type of secret (database, api_key, encryption)")
    created_at: datetime = Field(default_factory=datetime.utcnow, description="When the secret was created")
    last_accessed: Optional[datetime] = Field(default=None, description="When the secret was last accessed")
    expires_at: Optional[datetime] = Field(default=None, description="When the secret expires (optional)")


class ApplicationSecret(ApplicationSecretBase, table=True):
    """Application Secret model for storing secret metadata."""
    __tablename__ = "application_secrets"

    id: Optional[str] = Field(default=None, primary_key=True, description="Unique identifier for the secret")
    # Note: The actual encrypted value would be stored in Dapr's secret store, not in the database
    permissions: List[str] = Field(sa_column=Column(JSON), default=[], description="List of services/applications that can access this secret")


class ApplicationSecretCreate(ApplicationSecretBase):
    """Model for creating application secrets."""
    # This would contain the secret value that would be stored in Dapr's secret store
    secret_value: str = Field(description="Value of the secret to be stored in Dapr secret store")


class ApplicationSecretResponse(ApplicationSecretBase):
    """Model for application secret responses."""
    id: str
    permissions: List[str]

    class Config:
        from_attributes = True


class ApplicationSecretUpdate(SQLModel):
    """Model for updating application secrets."""
    last_accessed: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    permissions: Optional[List[str]] = Field(sa_column=Column(JSON), default=None)