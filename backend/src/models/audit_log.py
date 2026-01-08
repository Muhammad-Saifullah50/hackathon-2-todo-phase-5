"""Audit log entry model.

Stores task operation logs with timestamps for later querying.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import DateTime
from sqlalchemy.dialects.postgresql import JSON
from sqlmodel import Column, Field, SQLModel


class AuditLogEntry(SQLModel, table=True):
    __tablename__ = "audit_log"

    id: UUID = Field(default_factory=uuid4, primary_key=True)

    user_id: str = Field(index=True)
    task_id: UUID = Field(index=True)

    operation: str = Field(max_length=120)
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_type=DateTime(timezone=True),
        index=True,
    )

    details: dict = Field(default_factory=dict, sa_column=Column(JSON))
