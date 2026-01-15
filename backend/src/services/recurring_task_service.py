"""Recurring task creation logic for recurring reminders.

This module provides functionality for creating recurring tasks based on
scheduling patterns and managing their lifecycle.
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional
from datetime import datetime, timedelta
from enum import Enum
from dataclasses import dataclass
import pytz
from uuid import uuid4

from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client
from src.services.scheduler_service import scheduler_service, ScheduleType

logger = logging.getLogger(__name__)


class RecurrencePattern(Enum):
    """Types of recurrence patterns."""

    DAILY = "daily"
    WEEKLY = "weekly"
    BIWEEKLY = "biweekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"
    CUSTOM = "custom"


class RecurrenceRule:
    """Rule defining how a task recurs."""

    def __init__(
        self,
        pattern: RecurrencePattern,
        interval: int = 1,
        days_of_week: Optional[List[int]] = None,  # 0=Monday, 6=Sunday
        day_of_month: Optional[int] = None,  # 1-31
        month_of_year: Optional[int] = None,  # 1-12
        end_date: Optional[datetime] = None,
        occurrence_count: Optional[int] = None,
        timezone: str = "UTC"
    ):
        self.pattern = pattern
        self.interval = interval
        self.days_of_week = days_of_week or []
        self.day_of_month = day_of_month
        self.month_of_year = month_of_year
        self.end_date = end_date
        self.occurrence_count = occurrence_count
        self.timezone = timezone


@dataclass
class RecurringTask:
    """Representation of a recurring task."""

    id: str
    name: str
    description: str
    start_date: datetime
    rule: RecurrenceRule
    task_template: Dict[str, Any]  # Template for creating instances
    user_id: str
    created_at: datetime
    updated_at: datetime
    is_active: bool = True
    next_occurrence: Optional[datetime] = None
    last_occurrence: Optional[datetime] = None
    occurrence_count: int = 0


class RecurringTaskService:
    """Service for managing recurring tasks and their instances."""

    def __init__(self, dapr_client=None):
        self.dapr_client = dapr_client or dapr_service_client
        self._timezone = pytz.UTC

    async def create_recurring_task(
        self,
        name: str,
        description: str,
        start_date: datetime,
        rule: RecurrenceRule,
        task_template: Dict[str, Any],
        user_id: str
    ) -> str:
        """Create a new recurring task definition.

        Args:
            name: Name of the recurring task
            description: Description of the recurring task
            start_date: When the recurring task starts
            rule: Recurrence rule defining the pattern
            task_template: Template for creating task instances
            user_id: User ID

        Returns:
            Recurring task ID
        """
        recurring_task_id = f"recur-{uuid4()}"

        # Calculate first occurrence
        first_occurrence = self._calculate_next_occurrence(
            start_date, rule, None
        )

        recurring_task = RecurringTask(
            id=recurring_task_id,
            name=name,
            description=description,
            start_date=start_date,
            rule=rule,
            task_template=task_template,
            user_id=user_id,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
            is_active=True,
            next_occurrence=first_occurrence
        )

        await self._save_recurring_task(recurring_task)

        # Schedule the first occurrence
        if first_occurrence:
            await self._schedule_first_occurrence(recurring_task)

        logger.info(f"Created recurring task {recurring_task_id}")
        return recurring_task_id

    async def _save_recurring_task(self, recurring_task: RecurringTask):
        """Save a recurring task to the state store."""
        rule_dict = {
            "pattern": recurring_task.rule.pattern.value,
            "interval": recurring_task.rule.interval,
            "days_of_week": recurring_task.rule.days_of_week,
            "day_of_month": recurring_task.rule.day_of_month,
            "month_of_year": recurring_task.rule.month_of_year,
            "end_date": recurring_task.rule.end_date.isoformat() if recurring_task.rule.end_date else None,
            "occurrence_count": recurring_task.rule.occurrence_count,
            "timezone": recurring_task.rule.timezone
        }

        recurring_task_data = {
            "id": recurring_task.id,
            "name": recurring_task.name,
            "description": recurring_task.description,
            "start_date": recurring_task.start_date.isoformat(),
            "rule": rule_dict,
            "task_template": recurring_task.task_template,
            "user_id": recurring_task.user_id,
            "created_at": recurring_task.created_at.isoformat(),
            "updated_at": recurring_task.updated_at.isoformat(),
            "is_active": recurring_task.is_active,
            "next_occurrence": recurring_task.next_occurrence.isoformat() if recurring_task.next_occurrence else None,
            "last_occurrence": recurring_task.last_occurrence.isoformat() if recurring_task.last_occurrence else None,
            "occurrence_count": recurring_task.occurrence_count
        }

        await self.dapr_client.save_state(
            store_name="postgres-statestore",
            key=f"recurring-task-{recurring_task.id}",
            value=recurring_task_data
        )

    async def _schedule_first_occurrence(self, recurring_task: RecurringTask):
        """Schedule the first occurrence of a recurring task."""
        if not recurring_task.next_occurrence:
            return

        # Create a task template for the scheduler
        schedule_payload = {
            "action": "create_task",
            "title": recurring_task.task_template.get("title", recurring_task.name),
            "description": recurring_task.task_template.get("description", recurring_task.description),
            "due_date": recurring_task.next_occurrence.isoformat(),
            "recurring_task_id": recurring_task.id,
            "user_id": recurring_task.user_id
        }

        # Schedule the task creation
        await scheduler_service.create_schedule_job(
            name=f"Instance of {recurring_task.name}",
            schedule_type=ScheduleType.RECURRING,
            scheduled_time=recurring_task.next_occurrence,
            task_id=recurring_task.id,  # Use recurring task ID as placeholder
            user_id=recurring_task.user_id,
            payload=schedule_payload,
            recurrence_pattern=self._convert_rule_to_pattern(recurring_task.rule),
            timezone=recurring_task.rule.timezone
        )

    def _convert_rule_to_pattern(self, rule: RecurrenceRule) -> str:
        """Convert recurrence rule to a pattern string for the scheduler."""
        if rule.pattern == RecurrencePattern.DAILY:
            return f"every_{rule.interval}_days"
        elif rule.pattern == RecurrencePattern.WEEKLY:
            if rule.days_of_week:
                # For weekly with specific days, return a more complex pattern
                return f"weekly_on_days_{','.join(map(str, rule.days_of_week))}_every_{rule.interval}_weeks"
            return f"every_{rule.interval}_weeks"
        elif rule.pattern == RecurrencePattern.BIWEEKLY:
            return f"every_{rule.interval * 2}_weeks"
        elif rule.pattern == RecurrencePattern.MONTHLY:
            if rule.day_of_month:
                return f"monthly_on_day_{rule.day_of_month}_every_{rule.interval}_months"
            return f"every_{rule.interval}_months"
        elif rule.pattern == RecurrencePattern.YEARLY:
            return f"every_{rule.interval}_years"
        else:
            return f"custom_every_{rule.interval}_{rule.pattern.value}"

    def _calculate_next_occurrence(
        self,
        current_date: datetime,
        rule: RecurrenceRule,
        last_occurrence: Optional[datetime] = None
    ) -> Optional[datetime]:
        """Calculate the next occurrence based on the recurrence rule."""
        tz = pytz.timezone(rule.timezone) if rule.timezone in pytz.all_timezones else pytz.UTC
        current_local = current_date.astimezone(tz)

        if last_occurrence:
            last_local = last_occurrence.astimezone(tz)
        else:
            last_local = current_local

        if rule.pattern == RecurrencePattern.DAILY:
            next_date = last_local + timedelta(days=rule.interval)
        elif rule.pattern == RecurrencePattern.WEEKLY:
            # Move to next week
            next_date = last_local + timedelta(weeks=rule.interval)
            if rule.days_of_week:
                # Adjust to the next occurrence of the specified day(s)
                next_date = self._adjust_to_weekday(next_date, rule.days_of_week)
        elif rule.pattern == RecurrencePattern.BIWEEKLY:
            next_date = last_local + timedelta(weeks=rule.interval * 2)
        elif rule.pattern == RecurrencePattern.MONTHLY:
            # Add months by adjusting the date
            next_date = self._add_months(last_local, rule.interval)
            if rule.day_of_month:
                # Set to specific day of month
                next_date = next_date.replace(day=min(rule.day_of_month, next_date.day))
        elif rule.pattern == RecurrencePattern.YEARLY:
            next_date = self._add_years(last_local, rule.interval)
        else:  # CUSTOM
            # For custom patterns, use interval as days
            next_date = last_local + timedelta(days=rule.interval)

        # Check if it's past the end date
        if rule.end_date and next_date > rule.end_date.astimezone(tz):
            return None

        # Convert back to UTC for storage
        return next_date.astimezone(pytz.UTC)

    def _adjust_to_weekday(self, date: datetime, weekdays: List[int]) -> datetime:
        """Adjust date to the next occurrence of one of the specified weekdays."""
        # Convert weekdays to match Python's weekday (0=Monday, 6=Sunday)
        target_weekdays = set(weekdays)

        # Start from the given date
        current = date
        for _ in range(14):  # Check up to 2 weeks
            if current.weekday() in target_weekdays:
                return current
            current += timedelta(days=1)

        # If no match found in 2 weeks, return the original date
        return date

    def _add_months(self, date: datetime, months: int) -> datetime:
        """Add months to a date, handling month-end edge cases."""
        month = date.month - 1 + months
        year = date.year + month // 12
        month = month % 12 + 1
        day = min(date.day, self._days_in_month(year, month))
        return date.replace(year=year, month=month, day=day)

    def _add_years(self, date: datetime, years: int) -> datetime:
        """Add years to a date, handling leap year edge cases."""
        try:
            return date.replace(year=date.year + years)
        except ValueError:  # Leap day edge case
            # If Feb 29 and not a leap year, move to Feb 28
            return date.replace(year=date.year + years, day=28)

    def _days_in_month(self, year: int, month: int) -> int:
        """Get the number of days in a month."""
        if month in [1, 3, 5, 7, 8, 10, 12]:
            return 31
        elif month in [4, 6, 9, 11]:
            return 30
        else:  # February
            if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0):
                return 29
            else:
                return 28

    async def get_recurring_task(self, task_id: str) -> Optional[RecurringTask]:
        """Get a recurring task by ID."""
        try:
            task_data = await self.dapr_client.get_state(
                store_name="postgres-statestore",
                key=f"recurring-task-{task_id}"
            )

            if not task_data:
                return None

            return self._dict_to_recurring_task(task_data)

        except Exception as e:
            logger.error(f"Error retrieving recurring task {task_id}: {e}")
            return None

    async def get_recurring_tasks_by_user(self, user_id: str) -> List[RecurringTask]:
        """Get all recurring tasks for a user."""
        try:
            # In a real implementation with queryable state store, we'd query by user_id
            # For now, we'll scan all recurring tasks (not efficient but works for demo)

            # Since we can't query the state store directly with this SDK,
            # we'd need to maintain an index. For this implementation, we'll return empty
            # In a real system, there would be a user->tasks index maintained

            return []

        except Exception as e:
            logger.error(f"Error retrieving recurring tasks for user {user_id}: {e}")
            return []

    async def update_recurring_task(
        self,
        task_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        rule: Optional[RecurrenceRule] = None,
        task_template: Optional[Dict[str, Any]] = None,
        is_active: Optional[bool] = None
    ) -> bool:
        """Update a recurring task."""
        task = await self.get_recurring_task(task_id)
        if not task:
            return False

        # Update fields if provided
        if name is not None:
            task.name = name
        if description is not None:
            task.description = description
        if rule is not None:
            task.rule = rule
        if task_template is not None:
            task.task_template = task_template
        if is_active is not None:
            task.is_active = is_active

        task.updated_at = datetime.utcnow()

        # If rule changed, recalculate next occurrence
        if rule is not None and task.last_occurrence:
            task.next_occurrence = self._calculate_next_occurrence(
                datetime.utcnow(), rule, task.last_occurrence
            )

        await self._save_recurring_task(task)
        logger.info(f"Updated recurring task {task_id}")
        return True

    async def delete_recurring_task(self, task_id: str) -> bool:
        """Delete a recurring task and cancel its scheduled occurrences."""
        task = await self.get_recurring_task(task_id)
        if not task:
            return False

        # Cancel any scheduled occurrences for this task
        # This would involve finding and cancelling related scheduler jobs
        # In a real implementation, we'd maintain a relationship between
        # recurring tasks and their scheduled occurrences

        # Delete the recurring task record
        await self.dapr_client.delete_state(
            store_name="postgres-statestore",
            key=f"recurring-task-{task_id}"
        )

        logger.info(f"Deleted recurring task {task_id}")
        return True

    async def generate_task_instance(self, recurring_task: RecurringTask, occurrence_date: datetime) -> Dict[str, Any]:
        """Generate a task instance from a recurring task template."""
        # Create a task based on the template
        task_instance = recurring_task.task_template.copy()

        # Customize the instance based on occurrence
        task_instance["title"] = f"{task_instance.get('title', recurring_task.name)} - {occurrence_date.strftime('%Y-%m-%d')}"
        task_instance["due_date"] = occurrence_date.isoformat()
        task_instance["recurring_task_id"] = recurring_task.id
        task_instance["occurrence_date"] = occurrence_date.isoformat()

        return task_instance

    def _dict_to_recurring_task(self, data: Dict[str, Any]) -> RecurringTask:
        """Convert dictionary data to RecurringTask object."""
        rule_data = data["rule"]
        rule = RecurrenceRule(
            pattern=RecurrencePattern(rule_data["pattern"]),
            interval=rule_data["interval"],
            days_of_week=rule_data["days_of_week"],
            day_of_month=rule_data["day_of_month"],
            month_of_year=rule_data["month_of_year"],
            end_date=datetime.fromisoformat(rule_data["end_date"]) if rule_data["end_date"] else None,
            occurrence_count=rule_data["occurrence_count"],
            timezone=rule_data["timezone"]
        )

        return RecurringTask(
            id=data["id"],
            name=data["name"],
            description=data["description"],
            start_date=datetime.fromisoformat(data["start_date"]),
            rule=rule,
            task_template=data["task_template"],
            user_id=data["user_id"],
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
            is_active=data["is_active"],
            next_occurrence=datetime.fromisoformat(data["next_occurrence"]) if data["next_occurrence"] else None,
            last_occurrence=datetime.fromisoformat(data["last_occurrence"]) if data["last_occurrence"] else None,
            occurrence_count=data["occurrence_count"]
        )

    async def process_recurring_task_completion(self, recurring_task_id: str, occurrence_date: datetime):
        """Process the completion of a recurring task instance."""
        task = await self.get_recurring_task(recurring_task_id)
        if not task:
            return

        # Update the recurring task's occurrence tracking
        task.last_occurrence = occurrence_date
        task.occurrence_count += 1

        # Calculate next occurrence
        if task.is_active:
            task.next_occurrence = self._calculate_next_occurrence(
                occurrence_date, task.rule, occurrence_date
            )

        task.updated_at = datetime.utcnow()
        await self._save_recurring_task(task)

        logger.info(f"Processed completion of recurring task {recurring_task_id} occurrence on {occurrence_date}")


# Global instance for dependency injection
recurring_task_service = RecurringTaskService()
