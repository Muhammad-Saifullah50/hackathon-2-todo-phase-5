"""Task Event model for Dapr pub/sub integration."""

from datetime import datetime
from typing import Dict, Any, Optional
from sqlalchemy import Column, JSON
from sqlmodel import SQLModel, Field
from enum import Enum


class EventType(str, Enum):
    """Enumeration of possible task event types."""
    CREATED = "created"
    UPDATED = "updated"
    DELETED = "deleted"


class TaskEventBase(SQLModel):
    """Base model for task events."""
    task_id: str = Field(description="ID of the associated task")
    event_type: EventType = Field(description="Type of event (created, updated, deleted)")
    payload: Dict[str, Any] = Field(sa_column=Column(JSON), description="Event-specific data containing task information")
    correlation_id: Optional[str] = Field(default=None, description="Correlation ID for request tracing")
    user_id: str = Field(description="ID of the user who triggered the event")


class TaskEvent(TaskEventBase, table=True):
    """Task Event model for storing event data."""
    __tablename__ = "task_events"

    id: Optional[str] = Field(default=None, primary_key=True, description="Unique identifier for the event")
    timestamp: datetime = Field(default_factory=datetime.utcnow, description="When the event occurred")


class TaskEventCreate(TaskEventBase):
    """Model for creating task events."""
    pass


class TaskEventResponse(TaskEventBase):
    """Model for task event responses."""
    id: str
    timestamp: datetime

    class Config:
        from_attributes = True