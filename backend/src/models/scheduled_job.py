"""Scheduled Job model for Dapr Jobs API integration."""

from datetime import datetime
from typing import Dict, Any, Optional
from sqlalchemy import Column, JSON
from sqlmodel import SQLModel, Field
from enum import Enum


class JobType(str, Enum):
    """Enumeration of possible job types."""
    REMINDER = "reminder"
    RECURRING_TASK = "recurring_task"
    NOTIFICATION = "notification"
    SYNC = "sync"


class JobStatus(str, Enum):
    """Enumeration of possible job statuses."""
    PENDING = "pending"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"


class ScheduledJobBase(SQLModel):
    """Base model for scheduled jobs."""
    job_type: JobType = Field(description="Type of job (reminder, recurring_task, notification)")
    task_id: Optional[str] = Field(default=None, description="Associated task ID (if applicable)")
    user_id: str = Field(description="ID of the user the job is for")
    scheduled_time: datetime = Field(description="When the job should execute")
    payload: Dict[str, Any] = Field(sa_column=Column(JSON), default={}, description="Job-specific data and parameters")


class ScheduledJob(ScheduledJobBase, table=True):
    """Scheduled Job model for storing scheduled job data."""
    __tablename__ = "scheduled_jobs"

    id: Optional[str] = Field(default=None, primary_key=True, description="Unique identifier for the job")
    execution_status: JobStatus = Field(default=JobStatus.PENDING, description="Current status (pending, executing, completed, failed)")
    retry_count: int = Field(default=0, description="Number of retry attempts made")
    max_retries: int = Field(default=3, description="Maximum number of retries allowed")
    created_at: datetime = Field(default_factory=datetime.utcnow, description="When the job was created")
    updated_at: datetime = Field(default_factory=datetime.utcnow, description="When the job was last updated")
    executed_at: Optional[datetime] = Field(default=None, description="When the job was executed (if completed)")


class ScheduledJobCreate(ScheduledJobBase):
    """Model for creating scheduled jobs."""
    pass


class ScheduledJobResponse(ScheduledJobBase):
    """Model for scheduled job responses."""
    id: str
    execution_status: JobStatus
    retry_count: int
    max_retries: int
    created_at: datetime
    updated_at: datetime
    executed_at: Optional[datetime]

    class Config:
        from_attributes = True


class ScheduledJobUpdate(SQLModel):
    """Model for updating scheduled jobs."""
    execution_status: Optional[JobStatus] = None
    retry_count: Optional[int] = None
    executed_at: Optional[datetime] = None