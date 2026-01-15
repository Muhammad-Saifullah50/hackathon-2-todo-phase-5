"""Audit logging service for secret access.

This module provides comprehensive audit logging for all secret access events,
including access requests, grants, revocations, and failed attempts.
"""

import logging
from typing import Dict, Any, List, Optional
from datetime import datetime, timedelta
from enum import Enum

from dapr.clients.exceptions import DaprInternalError
from fastapi import HTTPException, status

from src.services.dapr_client import dapr_service_client

logger = logging.getLogger(__name__)


class AuditAction(Enum):
    """Types of audit actions for secret access."""

    RETRIEVE = "retrieve"
    GRANT_ACCESS = "grant_access"
    REVOKE_ACCESS = "revoke_access"
    ROTATE = "rotate"
    DELETE = "delete"
    CREATE = "create"
    CHECK_PERMISSION = "check_permission"


class AuditResult(Enum):
    """Result of the audited action."""

    SUCCESS = "success"
    FAILURE = "failure"
    DENIED = "denied"
    ERROR = "error"


class SecretAuditService:
    """Service for auditing secret access and management operations.

    This service provides:
    - Comprehensive logging of all secret operations
    - Access pattern analysis and anomaly detection
    - Audit retention and archiving
    - Compliance reporting support

    Audit Configuration:
    - Default retention period: 90 days
    - Maximum audit entries: 10,000
    - Failed access alerts: enabled
    """

    # Configuration
    AUDIT_LOG_KEY = "secret-audit-log"
    MAX_AUDIT_ENTRIES = 10000
    RETENTION_DAYS = 90
    ALERT_FAILED_ATTEMPTS_THRESHOLD = 5  # Alert after 5 failed attempts

    def __init__(self, dapr_client=None):
        """Initialize secret audit service.

        Args:
            dapr_client: Optional Dapr client instance
        """
        self.dapr_client = dapr_client or dapr_service_client

    async def log_access(
        self,
        action: AuditAction,
        secret_key: str,
        user_id: Optional[str] = None,
        result: AuditResult = AuditResult.SUCCESS,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Log a secret access event.

        Args:
            action: Type of action performed
            secret_key: Key of the secret involved
            user_id: Optional ID of the user involved
            result: Result of the action
            ip_address: Optional IP address of the requester
            user_agent: Optional user agent string
            details: Optional additional details

        Returns:
            Audit entry ID
        """
        try:
            # Create audit entry
            entry_id = f"audit-{int(datetime.utcnow().timestamp())}"
            audit_entry = {
                "entry_id": entry_id,
                "timestamp": datetime.utcnow().isoformat(),
                "action": action.value,
                "secret_key": secret_key,
                "user_id": user_id,
                "result": result.value,
                "ip_address": ip_address,
                "user_agent": user_agent,
                "details": details or {},
            }

            # Get current audit log
            log_data = await self._get_audit_log()

            # Add new entry
            entries = log_data.get("entries", [])
            entries.append(audit_entry)

            # Enforce retention limit
            if len(entries) > self.MAX_AUDIT_ENTRIES:
                # Remove oldest entries
                entries = entries[-self.MAX_AUDIT_ENTRIES:]
                logger.warning(f"Audit log truncated to {self.MAX_AUDIT_ENTRIES} entries")

            log_data["entries"] = entries
            log_data["updated_at"] = datetime.utcnow().isoformat()

            # Save updated log
            await self.dapr_client.save_state(
                store_name="local-secret-store",
                key=self.AUDIT_LOG_KEY,
                value=log_data
            )

            # Check for failed access patterns
            if result != AuditResult.SUCCESS:
                await self._check_failed_access_patterns(secret_key, user_id)

            logger.info(f"Secret access logged: {action.value} on {secret_key}")
            return entry_id

        except DaprInternalError as e:
            logger.error(f"Dapr error logging access: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to log access: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error logging access: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to log access: {str(e)}"
            )

    async def get_audit_log(
        self,
        secret_key: Optional[str] = None,
        user_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """Get audit log entries with optional filters.

        Args:
            secret_key: Optional filter by specific secret key
            user_id: Optional filter by specific user
            start_date: Optional filter by start date
            end_date: Optional filter by end date
            limit: Maximum number of entries to return

        Returns:
            List of audit entries

        Raises:
            HTTPException: If retrieval fails
        """
        try:
            log_data = await self._get_audit_log()
            entries = log_data.get("entries", [])

            # Apply filters
            filtered = entries

            if secret_key:
                filtered = [e for e in filtered if e.get("secret_key") == secret_key]

            if user_id:
                filtered = [e for e in filtered if e.get("user_id") == user_id]

            if start_date:
                start_dt = datetime.fromisoformat(start_date)
                filtered = [e for e in filtered if datetime.fromisoformat(e["timestamp"]) >= start_dt]

            if end_date:
                end_dt = datetime.fromisoformat(end_date)
                filtered = [e for e in filtered if datetime.fromisoformat(e["timestamp"]) <= end_dt]

            # Sort by timestamp (newest first) and limit
            filtered.sort(key=lambda e: e["timestamp"], reverse=True)

            return filtered[:limit]

        except DaprInternalError as e:
            logger.error(f"Dapr error getting audit log: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to get audit log: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error getting audit log: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to get audit log: {str(e)}"
            )

    async def get_compliance_report(
        self,
        report_type: str = "summary",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Generate a compliance report from audit logs.

        Args:
            report_type: Type of report (summary, detailed, user-specific)
            start_date: Optional start date for report period
            end_date: Optional end date for report period

        Returns:
            Compliance report data

        Raises:
            HTTPException: If report generation fails
        """
        try:
            entries = await self.get_audit_log(
                start_date=start_date,
                end_date=end_date,
                limit=10000
            )

            # Calculate statistics
            total_entries = len(entries)
            success_count = sum(1 for e in entries if e["result"] == AuditResult.SUCCESS.value)
            denied_count = sum(1 for e in entries if e["result"] == AuditResult.DENIED.value)
            failed_count = sum(1 for e in entries if e["result"] == AuditResult.FAILURE.value)

            # Count by action type
            action_counts = {}
            for entry in entries:
                action = entry["action"]
                action_counts[action] = action_counts.get(action, 0) + 1

            # Count by secret key
            secret_access_counts = {}
            for entry in entries:
                secret_key = entry["secret_key"]
                secret_access_counts[secret_key] = secret_access_counts.get(secret_key, 0) + 1

            report = {
                "generated_at": datetime.utcnow().isoformat(),
                "report_type": report_type,
                "period_start": start_date,
                "period_end": end_date,
                "statistics": {
                    "total_entries": total_entries,
                    "successful_access": success_count,
                    "denied_access": denied_count,
                    "failed_access": failed_count,
                    "success_rate": round((success_count / total_entries * 100) if total_entries > 0 else 0, 2),
                },
                "by_action_type": action_counts,
                "by_secret_key": secret_access_counts,
            }

            if report_type == "detailed":
                report["entries"] = entries[:1000]  # Limit detailed report

            return report

        except DaprInternalError as e:
            logger.error(f"Dapr error generating compliance report: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to generate report: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error generating compliance report: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to generate report: {str(e)}"
            )

    async def cleanup_old_entries(self) -> int:
        """Clean up audit entries older than retention period.

        Returns:
            Number of entries removed

        Raises:
            HTTPException: If cleanup fails
        """
        try:
            cutoff_date = datetime.utcnow() - timedelta(days=self.RETENTION_DAYS)

            log_data = await self._get_audit_log()
            entries = log_data.get("entries", [])

            # Find entries to remove
            entries_to_keep = []
            removed_count = 0

            for entry in entries:
                entry_date = datetime.fromisoformat(entry["timestamp"])
                if entry_date >= cutoff_date:
                    entries_to_keep.append(entry)
                else:
                    removed_count += 1

            # Update with filtered entries
            if removed_count > 0:
                log_data["entries"] = entries_to_keep
                log_data["updated_at"] = datetime.utcnow().isoformat()
                log_data["last_cleanup"] = datetime.utcnow().isoformat()

                await self.dapr_client.save_state(
                    store_name="local-secret-store",
                    key=self.AUDIT_LOG_KEY,
                    value=log_data
                )

                logger.info(f"Cleaned up {removed_count} old audit entries")

            return removed_count

        except DaprInternalError as e:
            logger.error(f"Dapr error cleaning up audit log: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to cleanup audit log: {str(e)}"
            )
        except Exception as e:
            logger.error(f"Unexpected error cleaning up audit log: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to cleanup audit log: {str(e)}"
            )

    async def _get_audit_log(self) -> Dict[str, Any]:
        """Get audit log from Dapr store."""
        try:
            log_data = await self.dapr_client.get_state(
                store_name="local-secret-store",
                key=self.AUDIT_LOG_KEY
            )
            return log_data or {"entries": [], "created_at": datetime.utcnow().isoformat()}
        except Exception as e:
            logger.error(f"Error getting audit log: {e}")
            return {"entries": [], "created_at": datetime.utcnow().isoformat()}

    async def _check_failed_access_patterns(self, secret_key: str, user_id: Optional[str]) -> None:
        """Check for suspicious access patterns and alert if needed.

        Args:
            secret_key: Key of the secret accessed
            user_id: Optional user ID involved
        """
        try:
            # Get recent failed attempts for this secret
            recent_entries = await self.get_audit_log(
                secret_key=secret_key,
                user_id=user_id,
                limit=20
            )

            failed_attempts = [
                e for e in recent_entries
                if e["result"] != AuditResult.SUCCESS.value
            ]

            if len(failed_attempts) >= self.ALERT_FAILED_ATTEMPTS_THRESHOLD:
                logger.warning(
                    f"Suspicious access pattern detected: {len(failed_attempts)} "
                    f"failed attempts for secret {secret_key} by user {user_id or 'unknown'}"
                )

                # In a real implementation, this would trigger an alert
                # e.g., send email, Slack notification, etc.

        except Exception as e:
            logger.error(f"Error checking access patterns: {e}")


# Global instance for dependency injection
secret_audit_service = SecretAuditService()
