"""Time zone handling service for scheduled reminders.

This module provides time zone conversion and scheduling capabilities
for reminders, ensuring they are delivered at the correct local time
for each user regardless of their geographic location.
"""

import logging
from typing import Dict, List, Optional, Union
from datetime import datetime, timedelta
import pytz
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)


class TimezoneService:
    """Service for handling time zone conversions and scheduling."""

    def __init__(self):
        """Initialize the timezone service."""
        # Pre-load common timezones for performance
        self.common_timezones = self._get_common_timezones()

    def _get_common_timezones(self) -> List[str]:
        """Get a list of common timezones."""
        return [
            "UTC",
            "US/Eastern",
            "US/Central",
            "US/Mountain",
            "US/Pacific",
            "Europe/London",
            "Europe/Paris",
            "Europe/Berlin",
            "Asia/Tokyo",
            "Asia/Shanghai",
            "Asia/Kolkata",
            "Australia/Sydney",
            "America/New_York",
            "America/Chicago",
            "America/Denver",
            "America/Los_Angeles",
            "America/Sao_Paulo",
            "Europe/Moscow",
            "Asia/Dubai"
        ]

    def validate_timezone(self, timezone_str: str) -> bool:
        """Validate if a timezone string is valid.

        Args:
            timezone_str: Timezone string to validate

        Returns:
            True if valid, False otherwise
        """
        try:
            ZoneInfo(timezone_str)
            return True
        except Exception:
            return False

    def get_timezone_offset(self, timezone_str: str, dt: Optional[datetime] = None) -> int:
        """Get the UTC offset for a timezone at a specific date/time.

        Args:
            timezone_str: Timezone string
            dt: Datetime to check (defaults to current time)

        Returns:
            UTC offset in seconds
        """
        if dt is None:
            dt = datetime.now()

        try:
            tz = ZoneInfo(timezone_str)
            localized_dt = dt.replace(tzinfo=tz)
            offset = localized_dt.utcoffset()
            if offset is not None:
                return int(offset.total_seconds())
            return 0
        except Exception as e:
            logger.error(f"Error getting timezone offset for {timezone_str}: {e}")
            return 0

    def convert_utc_to_timezone(self, utc_dt: datetime, target_timezone: str) -> datetime:
        """Convert a UTC datetime to a target timezone.

        Args:
            utc_dt: UTC datetime to convert
            target_timezone: Target timezone string

        Returns:
            Converted datetime in target timezone
        """
        if utc_dt.tzinfo is None:
            # Assume UTC if no timezone info
            utc_dt = utc_dt.replace(tzinfo=ZoneInfo("UTC"))
        elif str(utc_dt.tzinfo) != "UTC":
            # Convert to UTC first if not already
            utc_dt = utc_dt.astimezone(ZoneInfo("UTC"))

        try:
            target_tz = ZoneInfo(target_timezone)
            converted_dt = utc_dt.astimezone(target_tz)
            return converted_dt
        except Exception as e:
            logger.error(f"Error converting {utc_dt} to {target_timezone}: {e}")
            # Return original if conversion fails
            return utc_dt

    def convert_timezone_to_utc(self, local_dt: datetime, source_timezone: str) -> datetime:
        """Convert a local datetime in a specific timezone to UTC.

        Args:
            local_dt: Local datetime to convert
            source_timezone: Source timezone string

        Returns:
            Converted datetime in UTC
        """
        try:
            source_tz = ZoneInfo(source_timezone)
            if local_dt.tzinfo is None:
                # Assume naive datetime is in the specified timezone
                local_dt = local_dt.replace(tzinfo=source_tz)
            else:
                # Convert from the specified timezone to UTC
                local_dt = local_dt.astimezone(source_tz)

            utc_dt = local_dt.astimezone(ZoneInfo("UTC"))
            return utc_dt
        except Exception as e:
            logger.error(f"Error converting {local_dt} from {source_timezone} to UTC: {e}")
            # Return original if conversion fails
            return local_dt

    def get_user_local_time(self, user_timezone: str, utc_dt: Optional[datetime] = None) -> datetime:
        """Get the local time for a user in their timezone.

        Args:
            user_timezone: User's timezone
            utc_dt: UTC datetime (defaults to current UTC time)

        Returns:
            Local time in user's timezone
        """
        if utc_dt is None:
            utc_dt = datetime.utcnow().replace(tzinfo=ZoneInfo("UTC"))

        return self.convert_utc_to_timezone(utc_dt, user_timezone)

    def get_business_hours_range(
        self,
        user_timezone: str,
        start_hour: int = 9,
        end_hour: int = 17,
        current_dt: Optional[datetime] = None
    ) -> tuple[datetime, datetime]:
        """Get the start and end of business hours in user's timezone.

        Args:
            user_timezone: User's timezone
            start_hour: Start hour of business (24-hour format)
            end_hour: End hour of business (24-hour format)
            current_dt: Current datetime (defaults to now)

        Returns:
            Tuple of (business_start, business_end) in user's timezone
        """
        if current_dt is None:
            current_dt = datetime.now(ZoneInfo(user_timezone))
        elif current_dt.tzinfo is None:
            current_dt = current_dt.replace(tzinfo=ZoneInfo(user_timezone))

        # Get today's business hours in user's timezone
        business_start = current_dt.replace(hour=start_hour, minute=0, second=0, microsecond=0)
        business_end = current_dt.replace(hour=end_hour, minute=0, second=0, microsecond=0)

        return business_start, business_end

    def is_business_hours(
        self,
        user_timezone: str,
        check_dt: Optional[datetime] = None,
        start_hour: int = 9,
        end_hour: int = 17
    ) -> bool:
        """Check if a datetime is within business hours in user's timezone.

        Args:
            user_timezone: User's timezone
            check_dt: Datetime to check (defaults to now)
            start_hour: Start hour of business (24-hour format)
            end_hour: End hour of business (24-hour format)

        Returns:
            True if within business hours, False otherwise
        """
        if check_dt is None:
            check_dt = self.get_user_local_time(user_timezone)

        # Convert to user's timezone if not already
        if check_dt.tzinfo is None:
            check_dt = check_dt.replace(tzinfo=ZoneInfo(user_timezone))
        else:
            check_dt = self.convert_utc_to_timezone(check_dt, user_timezone)

        business_start, business_end = self.get_business_hours_range(
            user_timezone, start_hour, end_hour, check_dt
        )

        return business_start <= check_dt < business_end

    def adjust_datetime_for_timezone(
        self,
        utc_dt: datetime,
        user_timezone: str,
        preferred_time: Optional[datetime] = None
    ) -> datetime:
        """Adjust a UTC datetime to respect user's timezone preferences.

        Args:
            utc_dt: Original UTC datetime
            user_timezone: User's timezone
            preferred_time: Preferred local time for the user

        Returns:
            Adjusted datetime respecting timezone
        """
        if preferred_time is None:
            # Use same time of day in user's timezone
            user_local = self.convert_utc_to_timezone(utc_dt, user_timezone)
            return self.convert_timezone_to_utc(user_local, user_timezone)
        else:
            # Use preferred time in user's timezone
            user_local_now = self.get_user_local_time(user_timezone, utc_dt)
            adjusted_local = user_local_now.replace(
                hour=preferred_time.hour,
                minute=preferred_time.minute,
                second=preferred_time.second,
                microsecond=preferred_time.microsecond
            )
            return self.convert_timezone_to_utc(adjusted_local, user_timezone)

    def calculate_next_occurrence(
        self,
        start_datetime: datetime,
        timezone_str: str,
        recurrence_pattern: str,
        current_datetime: Optional[datetime] = None
    ) -> Optional[datetime]:
        """Calculate the next occurrence of a recurring event considering timezone.

        Args:
            start_datetime: Original start datetime in user's timezone
            timezone_str: User's timezone
            recurrence_pattern: Pattern like "daily", "weekly", "monthly", "every_X_hours", etc.
            current_datetime: Current datetime (defaults to now)

        Returns:
            Next occurrence datetime in UTC
        """
        if current_datetime is None:
            current_datetime = datetime.utcnow().replace(tzinfo=ZoneInfo("UTC"))

        # Convert to user's timezone
        start_local = self.convert_utc_to_timezone(start_datetime, timezone_str)
        current_local = self.convert_utc_to_timezone(current_datetime, timezone_str)

        # Parse the recurrence pattern
        pattern_lower = recurrence_pattern.lower()

        if pattern_lower == "daily":
            # If the event time has already passed today, schedule for tomorrow
            today_event_time = current_local.replace(
                hour=start_local.hour,
                minute=start_local.minute,
                second=start_local.second,
                microsecond=start_local.microsecond
            )

            if today_event_time > current_local:
                # Schedule for today
                next_occurrence_local = today_event_time
            else:
                # Schedule for tomorrow
                tomorrow = current_local + timedelta(days=1)
                next_occurrence_local = tomorrow.replace(
                    hour=start_local.hour,
                    minute=start_local.minute,
                    second=start_local.second,
                    microsecond=start_local.microsecond
                )

        elif pattern_lower == "weekly":
            # Schedule for the same day of week
            days_ahead = start_local.weekday() - current_local.weekday()
            if days_ahead <= 0:  # Target day already happened this week
                days_ahead += 7

            next_occurrence_local = (current_local + timedelta(days_ahead)).replace(
                hour=start_local.hour,
                minute=start_local.minute,
                second=start_local.second,
                microsecond=start_local.microsecond
            )

        elif pattern_lower == "monthly":
            # Schedule for the same day of month
            next_month = current_local.month + 1
            next_year = current_local.year
            if next_month > 12:
                next_month = 1
                next_year += 1

            # Handle month-end edge cases (e.g., Jan 31 -> Feb 28/29)
            day = min(start_local.day, self._days_in_month(next_year, next_month))

            next_occurrence_local = current_local.replace(
                year=next_year,
                month=next_month,
                day=day,
                hour=start_local.hour,
                minute=start_local.minute,
                second=start_local.second,
                microsecond=start_local.microsecond
            )

            # If the calculated date is in the past, increment month again
            if next_occurrence_local <= current_local:
                next_month = next_occurrence_local.month + 1
                next_year = next_occurrence_local.year
                if next_month > 12:
                    next_month = 1
                    next_year += 1

                day = min(start_local.day, self._days_in_month(next_year, next_month))
                next_occurrence_local = next_occurrence_local.replace(
                    year=next_year,
                    month=next_month,
                    day=day
                )

        elif pattern_lower.startswith("every_") and ("hour" in pattern_lower or "day" in pattern_lower or "week" in pattern_lower):
            # Parse patterns like "every_2_hours", "every_3_days", "every_1_week"
            try:
                parts = pattern_lower.split("_")
                if len(parts) >= 3:
                    quantity = int(parts[1])
                    unit = parts[2]

                    if "hour" in unit:
                        next_occurrence_local = current_local + timedelta(hours=quantity)
                    elif "day" in unit:
                        next_occurrence_local = current_local + timedelta(days=quantity)
                    elif "week" in unit:
                        next_occurrence_local = current_local + timedelta(weeks=quantity)
                    else:
                        # Default to daily if unrecognized
                        next_occurrence_local = current_local + timedelta(days=quantity)
            except (ValueError, IndexError):
                # Invalid pattern, default to daily
                next_occurrence_local = current_local + timedelta(days=1)

        else:
            # Unknown pattern, default to daily
            next_occurrence_local = current_local + timedelta(days=1)

        # Convert back to UTC
        next_occurrence_utc = self.convert_timezone_to_utc(next_occurrence_local, timezone_str)
        return next_occurrence_utc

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

    def get_timezone_info(self, timezone_str: str) -> Dict[str, Union[str, int, bool]]:
        """Get detailed information about a timezone.

        Args:
            timezone_str: Timezone string

        Returns:
            Dictionary with timezone information
        """
        try:
            tz = ZoneInfo(timezone_str)
            now = datetime.now(tz)

            return {
                "timezone": timezone_str,
                "abbreviation": now.strftime("%Z"),
                "offset_seconds": int(now.utcoffset().total_seconds()) if now.utcoffset() else 0,
                "offset_hours": round(int(now.utcoffset().total_seconds()) / 3600, 2) if now.utcoffset() else 0,
                "dst_active": bool(now.dst()) if now.dst() else False,
                "current_time": now.isoformat()
            }
        except Exception as e:
            logger.error(f"Error getting timezone info for {timezone_str}: {e}")
            return {
                "timezone": timezone_str,
                "error": str(e)
            }

    def get_common_timezones(self) -> List[str]:
        """Get a list of common timezones.

        Returns:
            List of common timezone strings
        """
        return self.common_timezones.copy()

    def is_dst_transition(self, timezone_str: str, dt: datetime) -> bool:
        """Check if a datetime is near a DST transition.

        Args:
            timezone_str: Timezone string
            dt: Datetime to check

        Returns:
            True if near DST transition, False otherwise
        """
        try:
            tz = ZoneInfo(timezone_str)
            dt_with_tz = dt.replace(tzinfo=tz)

            # Check the day before and after
            day_before = (dt_with_tz - timedelta(days=1)).astimezone(tz)
            day_after = (dt_with_tz + timedelta(days=1)).astimezone(tz)

            offset_before = day_before.utcoffset()
            offset_after = day_after.utcoffset()
            offset_current = dt_with_tz.utcoffset()

            return offset_before != offset_after or offset_current != offset_before

        except Exception as e:
            logger.error(f"Error checking DST transition for {timezone_str} at {dt}: {e}")
            return False


# Global instance for dependency injection
timezone_service = TimezoneService()
