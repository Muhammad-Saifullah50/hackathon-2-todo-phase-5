"""Notification preferences for a user.

This is a minimal model to support enabling/disabling reminders.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime
from sqlmodel import Field, SQLModel


class NotificationPreferences(SQLModel, table=True):
    __tablename__ = "notification_preferences"

    user_id: str = Field(foreign_key="user.id", primary_key=True)

    reminders_enabled: bool = Field(default=True)

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_type=DateTime(timezone=True),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_type=DateTime(timezone=True),
    )
