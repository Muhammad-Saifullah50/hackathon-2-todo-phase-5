"""Audit service.

Consumes AuditEvent events and persists them to the database.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.events import EventConsumer
from src.core.kafka_config import kafka_settings
from src.core.logging import get_logger
from src.models.audit_log import AuditLogEntry
from src.schemas.event_schemas import AuditEvent


logger = get_logger(__name__)


class AuditService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def record(self, event: AuditEvent) -> None:
        entry = AuditLogEntry(
            user_id=event.user_id,
            task_id=event.task_id,
            operation=str(event.data.get("operation", "")),
            timestamp=event.timestamp,
            details=event.data,
        )

        self.db.add(entry)
        await self.db.commit()

        logger.info(
            "Audit log recorded",
            extra={"user_id": event.user_id, "task_id": str(event.task_id), "event_id": event.event_id},
        )

    async def list_for_user(self, user_id: str, limit: int = 50) -> list[AuditLogEntry]:
        result = await self.db.execute(
            select(AuditLogEntry)
            .where(AuditLogEntry.user_id == user_id)
            .order_by(AuditLogEntry.timestamp.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def purge_old(self, retention_days: int = 30) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
        result = await self.db.execute(delete(AuditLogEntry).where(AuditLogEntry.timestamp < cutoff))
        await self.db.commit()
        # rowcount can be None for some DBs
        return int(getattr(result, "rowcount", 0) or 0)


def build_audit_consumer() -> EventConsumer[AuditEvent]:
    return EventConsumer(
        topic=kafka_settings.AUDIT_LOGS_TOPIC,
        group_id=kafka_settings.AUDIT_CONSUMER_GROUP,
        client_id="audit-consumer",
        value_model=AuditEvent,
    )
