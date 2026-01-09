"""Task service for business logic operations."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.core.sanitization import sanitize_html, sanitize_text
from src.models.task import Task, TaskCreate, TaskPriority, TaskResponse, TaskStatus
from src.models.tag import Tag
from src.models.task_tag import TaskTag
from src.schemas.event_schemas import (
    EventMetadata,
)
from src.schemas.task_schemas import PaginationInfo, TaskListResponse, TaskMetadata
from src.core.events import EventProducer, new_event_id, utcnow
from src.core.logging import get_request_id
from src.core.kafka_config import kafka_settings


class TaskService:
    """Service class for task-related business logic.

    This service layer separates business logic from the HTTP layer,
    making the code more testable and maintainable.

    Attributes:
        session: The async database session for database operations.
    """

    def __init__(self, session: AsyncSession, event_producer: EventProducer | None = None):
        """Initialize the TaskService.

        Args:
            session: The async database session.
            event_producer: Optional Kafka producer wrapper (for emitting events).
        """
        self.session = session
        self._event_producer = event_producer

    async def _ensure_relationships_loaded(self, task: Task) -> None:
        """Eagerly load task relationships to avoid lazy loading issues in async context.

        Args:
            task: The task instance to load relationships for.
        """
        await self.session.refresh(task, attribute_names=["task_tags"])

    async def create_task(self, task_data: TaskCreate, user_id: str) -> Task:
        """Create a new task for the authenticated user.

        Args:
            task_data: Validated task creation data from request.
            user_id: ID of the authenticated user from JWT token.

        Returns:
            Created Task instance with all fields populated.

        Raises:
            ValueError: If validation fails.
            SQLAlchemyError: If database operation fails.
        """
        # Sanitize user inputs to prevent XSS attacks
        sanitized_title = sanitize_text(task_data.title, max_length=100)
        sanitized_description = sanitize_text(task_data.description, max_length=500)
        sanitized_notes = sanitize_html(task_data.notes)  # Notes can contain basic formatting

        # Create Task instance
        task = Task(
            title=sanitized_title or task_data.title,  # Fallback to original if sanitization fails
            description=sanitized_description,
            status=TaskStatus.PENDING,  # Always pending on creation
            priority=task_data.priority or TaskPriority.MEDIUM,  # Default to MEDIUM
            due_date=task_data.due_date,  # Optional due date
            notes=sanitized_notes,  # Sanitized HTML notes
            user_id=user_id,
            # Timestamps are auto-set by TimestampMixin/database
        )

        # Add to session and commit
        self.session.add(task)
        await self.session.commit()
        await self.session.refresh(task)

        # Emit sync event for real-time updates
        if self._event_producer is not None:
            from src.schemas.event_schemas import SyncEvent, SyncEventType
            from src.core.events import new_event_id, utcnow
            from src.core.logging import get_request_id

            # Create a simplified task representation to avoid lazy loading
            task_data = {
                "id": str(task.id),
                "title": task.title,
                "description": task.description,
                "status": task.status.value if hasattr(task.status, 'value') else str(task.status),
                "priority": task.priority.value if hasattr(task.priority, 'value') else str(task.priority),
                "due_date": task.due_date.isoformat() if task.due_date else None,
                "notes": task.notes,
                "manual_order": task.manual_order,
                "user_id": task.user_id,
                "created_at": task.created_at.isoformat() if task.created_at else None,
                "updated_at": task.updated_at.isoformat() if task.updated_at else None,
                "completed_at": task.completed_at.isoformat() if task.completed_at else None,
                "deleted_at": task.deleted_at.isoformat() if task.deleted_at else None,
                "recurrence_pattern_id": str(task.recurrence_pattern_id) if task.recurrence_pattern_id else None,
                "tags": []  # Don't include tags to avoid lazy loading
            }

            sync_event = SyncEvent(
                event_id=new_event_id(),
                event_type=SyncEventType.TASK_SYNC,
                task_id=task.id,
                user_id=user_id,
                timestamp=utcnow(),
                data={
                    "action": "create",
                    "task": task_data,
                },
                metadata=EventMetadata(
                    correlation_id=get_request_id() or new_event_id(),
                    source="task-service",
                    version=1,
                ),
            )

            await self._event_producer.send_event(
                topic=kafka_settings.TASK_UPDATES_TOPIC,
                key=user_id,
                event=sync_event,
            )

            # Emit reminder event if task has a due date
            if task.due_date is not None:
                from src.schemas.event_schemas import ReminderEvent, ReminderEventType

                reminder_event = ReminderEvent(
                    event_id=new_event_id(),
                    event_type=ReminderEventType.REMINDER_SCHEDULED,
                    task_id=task.id,
                    user_id=user_id,
                    timestamp=utcnow(),
                    scheduled_for=task.due_date,
                    data={
                        "task_title": task.title,
                        "task_description": task.description,
                    },
                    metadata=EventMetadata(
                        correlation_id=get_request_id() or new_event_id(),
                        source="task-service",
                        version=1,
                    ),
                )

                await self._event_producer.send_event(
                    topic=kafka_settings.REMINDERS_TOPIC,
                    key=user_id,
                    event=reminder_event,
                )

        return task

    async def get_task(self, task_id: str, user_id: str) -> Task | None:
        """Get a single task by ID.

        Args:
            task_id: The ID of the task to retrieve.
            user_id: ID of the authenticated user.

        Returns:
            Task instance if found, None otherwise.
        """
        from src.models.task import Task
        from sqlalchemy.orm import selectinload

        query = (
            select(Task)
            .options(selectinload(Task.task_tags).selectinload(TaskTag.tag))
            .where(Task.id == task_id, Task.user_id == user_id)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def get_tasks(
        self,
        user_id: str,
        page: int = 1,
        limit: int = 20,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        search: str | None = None,
        due_date_from: datetime | None = None,
        due_date_to: datetime | None = None,
        has_due_date: bool | None = None,
        tag_ids: list[str] | None = None,
    ) -> TaskListResponse:
        """Get paginated list of tasks with filtering and sorting.

        Args:
            user_id: ID of the authenticated user.
            page: Page number (1-indexed, default: 1).
            limit: Items per page (default: 20, max: 100).
            status: Filter by task status (optional).
            priority: Filter by task priority (optional).
            sort_by: Field to sort by (default: "created_at").
            sort_order: Sort direction "asc" or "desc" (default: "desc").
            search: Search in task title and description (optional).
            due_date_from: Filter tasks due after this date (optional).
            due_date_to: Filter tasks due before this date (optional).
            has_due_date: Filter tasks with/without due dates (optional).
            tag_ids: List of tag IDs to filter by (optional). Tasks with ANY of the tags are returned.

        Returns:
            TaskListResponse with tasks, metadata, and pagination info.

        Raises:
            ValueError: If page/limit are invalid.
        """
        # Validate pagination parameters
        if page < 1:
            raise ValueError("Page must be >= 1")
        if limit < 1 or limit > 100:
            raise ValueError("Limit must be between 1 and 100")

        # Build base query with user filtering and soft delete exclusion
        filters = [
            Task.user_id == user_id,
            Task.deleted_at.is_(None),  # Exclude soft-deleted tasks
        ]

        # Add status filter if provided
        if status is not None:
            filters.append(Task.status == status)

        # Add priority filter if provided
        if priority is not None:
            filters.append(Task.priority == priority)

        # Add search filter if provided (searches title, description, and notes)
        if search is not None and search.strip():
            search_term = f"%{search.strip()}%"
            from sqlalchemy import or_
            filters.append(
                or_(
                    Task.title.ilike(search_term),
                    Task.description.ilike(search_term),
                    Task.notes.ilike(search_term)
                )
            )

        # Add due date filters if provided
        if due_date_from is not None:
            filters.append(Task.due_date >= due_date_from)

        if due_date_to is not None:
            filters.append(Task.due_date <= due_date_to)

        # Add has_due_date filter if provided
        if has_due_date is not None:
            if has_due_date:
                filters.append(Task.due_date.isnot(None))
            else:
                filters.append(Task.due_date.is_(None))

        # Add tag filter if provided (tasks with ANY of the specified tags)
        if tag_ids is not None and len(tag_ids) > 0:
            # Convert string IDs to UUID
            tag_uuids = [UUID(tag_id) for tag_id in tag_ids]
            # Subquery to find task IDs that have any of the specified tags
            tag_subquery = (
                select(TaskTag.task_id)
                .where(TaskTag.tag_id.in_(tag_uuids))
                .distinct()
            )
            filters.append(Task.id.in_(tag_subquery))

        # Build count query for pagination
        count_query = select(func.count()).select_from(Task).where(and_(*filters))
        count_result = await self.session.execute(count_query)
        total_items = count_result.scalar_one()

        # Calculate pagination values
        total_pages = (total_items + limit - 1) // limit  # Ceiling division
        has_next = page < total_pages
        has_prev = page > 1

        # Build main query with sorting and pagination
        query = select(Task).where(and_(*filters))

        # Eager load task_tags with associated tag for each task, and subtasks
        query = query.options(
            selectinload(Task.task_tags).selectinload(TaskTag.tag),
            selectinload(Task.subtasks)
        )

        # Apply sorting
        # Use manual_order as primary sort when sort_by is "manual_order" or "created_at" (default)
        # This allows manual reordering to take precedence when no explicit sort is applied
        if sort_by == "manual_order" or sort_by == "created_at":
            # Sort by manual_order first (nulls last), then by created_at as secondary
            if sort_order == "desc":
                query = query.order_by(
                    Task.manual_order.desc().nulls_last(),
                    Task.created_at.desc()
                )
            else:
                query = query.order_by(
                    Task.manual_order.asc().nulls_last(),
                    Task.created_at.asc()
                )
        else:
            # For other sort columns, use direct sorting
            sort_column = getattr(Task, sort_by, Task.created_at)
            if sort_order == "desc":
                query = query.order_by(sort_column.desc())
            else:
                query = query.order_by(sort_column.asc())

        # Apply pagination
        offset = (page - 1) * limit
        query = query.offset(offset).limit(limit)

        # Execute query
        result = await self.session.execute(query)
        tasks = result.scalars().all()

        # Convert tasks to TaskResponse with tags
        task_responses = [TaskResponse.from_task(task) for task in tasks]

        # Get metadata counts
        metadata = await self._get_task_metadata(user_id)

        # Build response
        pagination = PaginationInfo(
            page=page,
            limit=limit,
            total_items=total_items,
            total_pages=total_pages,
            has_next=has_next,
            has_prev=has_prev,
        )

        return TaskListResponse(
            tasks=task_responses,
            metadata=metadata,
            pagination=pagination,
        )

    async def _get_task_metadata(self, user_id: str) -> TaskMetadata:
        """Get task count metadata for a user.

        Args:
            user_id: ID of the user.

        Returns:
            TaskMetadata with count statistics.
        """
        # Active tasks count
        active_query = (
            select(func.count())
            .select_from(Task)
            .where(and_(Task.user_id == user_id, Task.deleted_at.is_(None)))
        )
        active_result = await self.session.execute(active_query)
        total_active = active_result.scalar_one()

        # Pending tasks count
        pending_query = (
            select(func.count())
            .select_from(Task)
            .where(
                and_(
                    Task.user_id == user_id,
                    Task.deleted_at.is_(None),
                    Task.status == TaskStatus.PENDING,
                )
            )
        )
        pending_result = await self.session.execute(pending_query)
        total_pending = pending_result.scalar_one()

        # Completed tasks count
        completed_query = (
            select(func.count())
            .select_from(Task)
            .where(
                and_(
                    Task.user_id == user_id,
                    Task.deleted_at.is_(None),
                    Task.status == TaskStatus.COMPLETED,
                )
            )
        )
        completed_result = await self.session.execute(completed_query)
        total_completed = completed_result.scalar_one()

        # Deleted tasks count
        deleted_query = (
            select(func.count())
            .select_from(Task)
            .where(and_(Task.user_id == user_id, Task.deleted_at.isnot(None)))
        )
        deleted_result = await self.session.execute(deleted_query)
        total_deleted = deleted_result.scalar_one()

        return TaskMetadata(
            total_pending=total_pending,
            total_completed=total_completed,
            total_active=total_active,
            total_deleted=total_deleted,
        )

    async def update_task(
        self,
        task_id: str,
        user_id: str,
        title: str | None = None,
        description: str | None = None,
        due_date: datetime | None = None,
        notes: str | None = None,
        manual_order: int | None = None,
        priority: TaskPriority | None = None,
    ) -> Task:
        """Update a task's fields.

        Args:
            task_id: UUID of the task to update.
            user_id: ID of the authenticated user (for ownership verification).
            title: New title (optional).
            description: New description (optional).
            due_date: New due date (optional).
            notes: New notes (optional).
            manual_order: New manual order (optional).
            priority: New priority level (optional).

        Returns:
            Updated Task instance.

        Raises:
            ValueError: If no fields to update, values unchanged, or task not found.
            PermissionError: If user doesn't own the task.
        """
        # Validate at least one field is provided
        if all(
            field is None
            for field in [title, description, due_date, notes, manual_order, priority]
        ):
            raise ValueError("At least one field must be provided")

        # Fetch the task
        from uuid import UUID

        query = select(Task).where(
            and_(Task.id == UUID(task_id), Task.deleted_at.is_(None))
        )
        result = await self.session.execute(query)
        task = result.scalar_one_or_none()

        if not task:
            raise ValueError(f"Task with ID {task_id} not found")

        # Verify ownership
        if task.user_id != user_id:
            raise PermissionError("You don't have permission to update this task")

        # Check if values are actually changing
        has_changes = False

        if title is not None and title != task.title:
            task.title = title
            has_changes = True

        if description is not None and description != task.description:
            task.description = description
            has_changes = True

        if due_date is not None and due_date != task.due_date:
            task.due_date = due_date
            has_changes = True

        if notes is not None and notes != task.notes:
            task.notes = notes
            has_changes = True

        if manual_order is not None and manual_order != task.manual_order:
            task.manual_order = manual_order
            has_changes = True

        if priority is not None and priority != task.priority:
            task.priority = priority
            has_changes = True

        if not has_changes:
            raise ValueError("No changes detected. Provided values are identical to current values")

        # Update updated_at timestamp (handled by trigger, but set explicitly for clarity)
        task.updated_at = datetime.now(timezone.utc)

        # Commit changes
        self.session.add(task)
        await self.session.commit()
        await self.session.refresh(task)

        # Emit sync event for real-time updates
        if self._event_producer is not None:
            from src.schemas.event_schemas import SyncEvent, SyncEventType
            from src.core.events import new_event_id, utcnow
            from src.core.logging import get_request_id

            # Create a simplified task representation to avoid lazy loading
            task_data = {
                "id": str(task.id),
                "title": task.title,
                "description": task.description,
                "status": task.status.value if hasattr(task.status, 'value') else str(task.status),
                "priority": task.priority.value if hasattr(task.priority, 'value') else str(task.priority),
                "due_date": task.due_date.isoformat() if task.due_date else None,
                "notes": task.notes,
                "manual_order": task.manual_order,
                "user_id": task.user_id,
                "created_at": task.created_at.isoformat() if task.created_at else None,
                "updated_at": task.updated_at.isoformat() if task.updated_at else None,
                "completed_at": task.completed_at.isoformat() if task.completed_at else None,
                "deleted_at": task.deleted_at.isoformat() if task.deleted_at else None,
                "recurrence_pattern_id": str(task.recurrence_pattern_id) if task.recurrence_pattern_id else None,
                "tags": []  # Don't include tags to avoid lazy loading
            }

            sync_event = SyncEvent(
                event_id=new_event_id(),
                event_type=SyncEventType.TASK_SYNC,
                task_id=task.id,
                user_id=user_id,
                timestamp=utcnow(),
                data={
                    "action": "update",
                    "task": task_data,
                    "changed_fields": {
                        "title": title if title is not None else None,
                        "description": description if description is not None else None,
                        "due_date": due_date.isoformat() if due_date is not None else None,
                        "notes": notes if notes is not None else None,
                        "manual_order": manual_order if manual_order is not None else None,
                        "priority": priority if priority is not None else None,
                    },
                },
                metadata=EventMetadata(
                    correlation_id=get_request_id() or new_event_id(),
                    source="task-service",
                    version=1,
                ),
            )

            await self._event_producer.send_event(
                topic=kafka_settings.TASK_UPDATES_TOPIC,
                key=user_id,
                event=sync_event,
            )

            # Emit reminder event if task has a due date and it was changed
            if due_date is not None:
                from src.schemas.event_schemas import ReminderEvent, ReminderEventType

                reminder_event = ReminderEvent(
                    event_id=new_event_id(),
                    event_type=ReminderEventType.REMINDER_SCHEDULED,
                    task_id=task.id,
                    user_id=user_id,
                    timestamp=utcnow(),
                    scheduled_for=due_date,
                    data={
                        "task_title": task.title,
                        "task_description": task.description,
                    },
                    metadata=EventMetadata(
                        correlation_id=get_request_id() or new_event_id(),
                        source="task-service",
                        version=1,
                    ),
                )

                await self._event_producer.send_event(
                    topic=kafka_settings.REMINDERS_TOPIC,
                    key=user_id,
                    event=reminder_event,
                )

        return task

    async def toggle_task_status(self, task_id: str, user_id: str) -> Task:
        """Toggle a task's status between pending and completed.

        Args:
            task_id: UUID of the task to toggle.
            user_id: ID of the authenticated user (for ownership verification).

        Returns:
            Updated Task instance with new status.

        Raises:
            ValueError: If task not found.
            PermissionError: If user doesn't own the task.
        """
        from uuid import UUID

        # Fetch the task
        query = select(Task).where(
            and_(Task.id == UUID(task_id), Task.deleted_at.is_(None))
        )
        result = await self.session.execute(query)
        task = result.scalar_one_or_none()

        if not task:
            raise ValueError(f"Task with ID {task_id} not found")

        # Verify ownership
        if task.user_id != user_id:
            raise PermissionError("You don't have permission to update this task")

        # Toggle status
        was_pending = task.status == TaskStatus.PENDING
        if was_pending:
            task.status = TaskStatus.COMPLETED
            task.completed_at = datetime.now(timezone.utc)
        else:
            task.status = TaskStatus.PENDING
            task.completed_at = None

        # Update timestamp
        task.updated_at = datetime.now(timezone.utc)

        # Commit changes
        self.session.add(task)
        await self.session.commit()
        await self.session.refresh(task)

        # Emit recurring task event if applicable (keep this for recurring tasks)
        if was_pending and task.status == TaskStatus.COMPLETED and task.recurrence_pattern_id:
            from src.schemas.event_schemas import RecurringTaskEvent, RecurringTaskEventType
            from src.core.events import new_event_id, utcnow
            from src.core.logging import get_request_id

            if self._event_producer is not None:
                # Load relationships before serialization
                await self._ensure_relationships_loaded(task)

                recurring_event = RecurringTaskEvent(
                    event_id=new_event_id(),
                    event_type=RecurringTaskEventType.RECURRING_TASK_COMPLETED,
                    task_id=task.id,
                    user_id=task.user_id,
                    timestamp=utcnow(),
                    data={
                        "recurrence_pattern_id": str(task.recurrence_pattern_id),
                        "task": TaskResponse.from_task(task).model_dump(mode="json"),
                    },
                    metadata=EventMetadata(
                        correlation_id=get_request_id() or new_event_id(),
                        source="task-service",
                        version=1,
                    ),
                )

                await self._event_producer.send_event(
                    topic=kafka_settings.RECURRING_TASKS_TOPIC,
                    key=str(task.user_id),
                    event=recurring_event,
                )

        # Emit sync event for real-time updates
        if self._event_producer is not None:
            from src.schemas.event_schemas import SyncEvent, SyncEventType
            from src.core.events import new_event_id, utcnow
            from src.core.logging import get_request_id

            # Create a simplified task representation to avoid lazy loading
            task_data = {
                "id": str(task.id),
                "title": task.title,
                "description": task.description,
                "status": task.status.value if hasattr(task.status, 'value') else str(task.status),
                "priority": task.priority.value if hasattr(task.priority, 'value') else str(task.priority),
                "due_date": task.due_date.isoformat() if task.due_date else None,
                "notes": task.notes,
                "manual_order": task.manual_order,
                "user_id": task.user_id,
                "created_at": task.created_at.isoformat() if task.created_at else None,
                "updated_at": task.updated_at.isoformat() if task.updated_at else None,
                "completed_at": task.completed_at.isoformat() if task.completed_at else None,
                "deleted_at": task.deleted_at.isoformat() if task.deleted_at else None,
                "recurrence_pattern_id": str(task.recurrence_pattern_id) if task.recurrence_pattern_id else None,
                "tags": []  # Don't include tags to avoid lazy loading
            }

            sync_event = SyncEvent(
                event_id=new_event_id(),
                event_type=SyncEventType.TASK_SYNC,
                task_id=task.id,
                user_id=user_id,
                timestamp=utcnow(),
                data={
                    "action": "toggle",
                    "task": task_data,
                    "was_pending": was_pending,
                },
                metadata=EventMetadata(
                    correlation_id=get_request_id() or new_event_id(),
                    source="task-service",
                    version=1,
                ),
            )

            await self._event_producer.send_event(
                topic=kafka_settings.TASK_UPDATES_TOPIC,
                key=user_id,
                event=sync_event,
            )

        return task

    async def complete_task(self, task_id: str, user_id: str) -> Task:
        """Mark a task as complete.

        Args:
            task_id: UUID of the task to complete.
            user_id: ID of the authenticated user.

        Returns:
            Updated Task instance with COMPLETED status.

        Raises:
            ValueError: If task not found.
        """
        # Just use toggle_task_status which handles the logic
        return await self.toggle_task_status(task_id, user_id)

    async def delete_task(self, task_id: str, user_id: str) -> Task:
        """Soft delete a task.

        Args:
            task_id: UUID of the task to delete.
            user_id: ID of the authenticated user.

        Returns:
            Deleted Task instance.

        Raises:
            ValueError: If task not found.
        """
        return await self.soft_delete_task(task_id, user_id)

    async def bulk_toggle_status(
        self, task_ids: list[str], target_status: TaskStatus, user_id: str
    ) -> list[Task]:
        """Toggle multiple tasks to a target status atomically.

        Args:
            task_ids: List of task UUIDs to toggle (max 50).
            target_status: The status to set for all tasks.
            user_id: ID of the authenticated user (for ownership verification).

        Returns:
            List of updated Task instances.

        Raises:
            ValueError: If task_ids is empty, exceeds 50 tasks, or any task not found.
            PermissionError: If user doesn't own all tasks.
        """
        from uuid import UUID

        # Validate input
        if not task_ids:
            raise ValueError("task_ids cannot be empty")

        if len(task_ids) > 50:
            raise ValueError("Maximum 50 tasks per bulk operation")

        # Convert to UUIDs
        uuid_list = [UUID(task_id) for task_id in task_ids]

        # Fetch all tasks
        query = select(Task).where(
            and_(Task.id.in_(uuid_list), Task.deleted_at.is_(None))
        )
        result = await self.session.execute(query)
        tasks = list(result.scalars().all())

        # Verify all tasks found
        if len(tasks) != len(task_ids):
            raise ValueError(
                f"Found {len(tasks)} tasks but expected {len(task_ids)}. Some tasks may not exist."
            )

        # Verify ownership of all tasks
        for task in tasks:
            if task.user_id != user_id:
                raise PermissionError(
                    f"You don't have permission to update task {task.id}"
                )

        # Update all tasks
        now = datetime.now(timezone.utc)
        completed_at = now if target_status == TaskStatus.COMPLETED else None

        for task in tasks:
            task.status = target_status
            task.completed_at = completed_at
            task.updated_at = now
            self.session.add(task)

        # Commit all changes atomically
        await self.session.commit()

        # Refresh all tasks
        for task in tasks:
            await self.session.refresh(task)

        # Emit sync events for real-time updates
        if self._event_producer is not None:
            from src.schemas.event_schemas import SyncEvent, SyncEventType
            from src.core.events import new_event_id, utcnow
            from src.core.logging import get_request_id

            for task in tasks:
                # Create a simplified task representation to avoid lazy loading
                task_data = {
                    "id": str(task.id),
                    "title": task.title,
                    "description": task.description,
                    "status": task.status.value if hasattr(task.status, 'value') else str(task.status),
                    "priority": task.priority.value if hasattr(task.priority, 'value') else str(task.priority),
                    "due_date": task.due_date.isoformat() if task.due_date else None,
                    "notes": task.notes,
                    "manual_order": task.manual_order,
                    "user_id": task.user_id,
                    "created_at": task.created_at.isoformat() if task.created_at else None,
                    "updated_at": task.updated_at.isoformat() if task.updated_at else None,
                    "completed_at": task.completed_at.isoformat() if task.completed_at else None,
                    "deleted_at": task.deleted_at.isoformat() if task.deleted_at else None,
                    "recurrence_pattern_id": str(task.recurrence_pattern_id) if task.recurrence_pattern_id else None,
                    "tags": []  # Don't include tags to avoid lazy loading
                }

                sync_event = SyncEvent(
                    event_id=new_event_id(),
                    event_type=SyncEventType.TASK_SYNC,
                    task_id=task.id,
                    user_id=user_id,
                    timestamp=utcnow(),
                    data={
                        "action": "bulk_toggle",
                        "target_status": target_status.value if hasattr(target_status, 'value') else str(target_status),
                        "task": task_data,
                    },
                    metadata=EventMetadata(
                        correlation_id=get_request_id() or new_event_id(),
                        source="task-service",
                        version=1,
                    ),
                )

                await self._event_producer.send_event(
                    topic=kafka_settings.TASK_UPDATES_TOPIC,
                    key=user_id,
                    event=sync_event,
                )

        return tasks

    async def soft_delete_task(self, task_id: str, user_id: str) -> Task:
        """Soft delete a task by setting deleted_at timestamp.

        Args:
            task_id: UUID of the task to delete.
            user_id: ID of the authenticated user (for ownership verification).

        Returns:
            Soft-deleted Task instance with deleted_at timestamp.

        Raises:
            ValueError: If task not found.
            PermissionError: If user doesn't own the task.
        """
        from uuid import UUID

        # Fetch the task
        query = select(Task).where(
            and_(Task.id == UUID(task_id), Task.deleted_at.is_(None))
        )
        result = await self.session.execute(query)
        task = result.scalar_one_or_none()

        if not task:
            raise ValueError(f"Task with ID {task_id} not found")

        # Verify ownership
        if task.user_id != user_id:
            raise PermissionError("You don't have permission to delete this task")

        # Set deleted_at timestamp
        task.deleted_at = datetime.now(timezone.utc)
        task.updated_at = datetime.now(timezone.utc)

        # Commit changes
        self.session.add(task)
        await self.session.commit()
        await self.session.refresh(task)

        # Emit sync event for real-time updates
        if self._event_producer is not None:
            from src.schemas.event_schemas import SyncEvent, SyncEventType
            from src.core.events import new_event_id, utcnow
            from src.core.logging import get_request_id

            # Create a simplified task representation to avoid lazy loading
            task_data = {
                "id": str(task.id),
                "title": task.title,
                "description": task.description,
                "status": task.status.value if hasattr(task.status, 'value') else str(task.status),
                "priority": task.priority.value if hasattr(task.priority, 'value') else str(task.priority),
                "due_date": task.due_date.isoformat() if task.due_date else None,
                "notes": task.notes,
                "manual_order": task.manual_order,
                "user_id": task.user_id,
                "created_at": task.created_at.isoformat() if task.created_at else None,
                "updated_at": task.updated_at.isoformat() if task.updated_at else None,
                "completed_at": task.completed_at.isoformat() if task.completed_at else None,
                "deleted_at": task.deleted_at.isoformat() if task.deleted_at else None,
                "recurrence_pattern_id": str(task.recurrence_pattern_id) if task.recurrence_pattern_id else None,
                "tags": []  # Don't include tags to avoid lazy loading
            }

            sync_event = SyncEvent(
                event_id=new_event_id(),
                event_type=SyncEventType.TASK_SYNC,
                task_id=task.id,
                user_id=user_id,
                timestamp=utcnow(),
                data={
                    "action": "delete",
                    "task": task_data,
                },
                metadata=EventMetadata(
                    correlation_id=get_request_id() or new_event_id(),
                    source="task-service",
                    version=1,
                ),
            )

            await self._event_producer.send_event(
                topic=kafka_settings.TASK_UPDATES_TOPIC,
                key=user_id,
                event=sync_event,
            )

        return task

    async def bulk_delete_tasks(self, task_ids: list[str], user_id: str) -> list[Task]:
        """Soft delete multiple tasks atomically.

        Args:
            task_ids: List of task UUIDs to delete (max 50).
            user_id: ID of the authenticated user (for ownership verification).

        Returns:
            List of soft-deleted Task instances.

        Raises:
            ValueError: If task_ids is empty, exceeds 50 tasks, or any task not found.
            PermissionError: If user doesn't own all tasks.
        """
        from uuid import UUID

        # Validate input
        if not task_ids:
            raise ValueError("task_ids cannot be empty")

        if len(task_ids) > 50:
            raise ValueError("Maximum 50 tasks per bulk operation")

        # Convert to UUIDs
        uuid_list = [UUID(task_id) for task_id in task_ids]

        # Fetch all tasks
        query = select(Task).where(
            and_(Task.id.in_(uuid_list), Task.deleted_at.is_(None))
        )
        result = await self.session.execute(query)
        tasks = list(result.scalars().all())

        # Verify all tasks found
        if len(tasks) != len(task_ids):
            raise ValueError(
                f"Found {len(tasks)} tasks but expected {len(task_ids)}. Some tasks may not exist."
            )

        # Verify ownership of all tasks
        for task in tasks:
            if task.user_id != user_id:
                raise PermissionError(
                    f"You don't have permission to delete task {task.id}"
                )

        # Soft delete all tasks
        now = datetime.now(timezone.utc)

        for task in tasks:
            task.deleted_at = now
            task.updated_at = now
            self.session.add(task)

        # Commit all changes atomically
        await self.session.commit()

        # Refresh all tasks
        for task in tasks:
            await self.session.refresh(task)

        # Emit sync events for real-time updates
        if self._event_producer is not None:
            from src.schemas.event_schemas import SyncEvent, SyncEventType
            from src.core.events import new_event_id, utcnow
            from src.core.logging import get_request_id

            for task in tasks:
                # Create a simplified task representation to avoid lazy loading
                task_data = {
                    "id": str(task.id),
                    "title": task.title,
                    "description": task.description,
                    "status": task.status.value if hasattr(task.status, 'value') else str(task.status),
                    "priority": task.priority.value if hasattr(task.priority, 'value') else str(task.priority),
                    "due_date": task.due_date.isoformat() if task.due_date else None,
                    "notes": task.notes,
                    "manual_order": task.manual_order,
                    "user_id": task.user_id,
                    "created_at": task.created_at.isoformat() if task.created_at else None,
                    "updated_at": task.updated_at.isoformat() if task.updated_at else None,
                    "completed_at": task.completed_at.isoformat() if task.completed_at else None,
                    "deleted_at": task.deleted_at.isoformat() if task.deleted_at else None,
                    "recurrence_pattern_id": str(task.recurrence_pattern_id) if task.recurrence_pattern_id else None,
                    "tags": []  # Don't include tags to avoid lazy loading
                }

                sync_event = SyncEvent(
                    event_id=new_event_id(),
                    event_type=SyncEventType.TASK_SYNC,
                    task_id=task.id,
                    user_id=user_id,
                    timestamp=utcnow(),
                    data={
                        "action": "bulk_delete",
                        "task": task_data,
                    },
                    metadata=EventMetadata(
                        correlation_id=get_request_id() or new_event_id(),
                        source="task-service",
                        version=1,
                    ),
                )

                await self._event_producer.send_event(
                    topic=kafka_settings.TASK_UPDATES_TOPIC,
                    key=user_id,
                    event=sync_event,
                )

        return tasks

    async def reorder_tasks(self, task_ids: list[str], user_id: str) -> list[Task]:
        """Reorder tasks by updating their manual_order field.

        Args:
            task_ids: Ordered list of task UUIDs representing the new order.
            user_id: ID of the authenticated user (for ownership verification).

        Returns:
            List of updated Task instances with new manual_order values.

        Raises:
            ValueError: If task_ids is empty, exceeds 100 tasks, or any task not found.
            PermissionError: If user doesn't own all tasks.
        """
        from uuid import UUID as UUIDType

        # Validate input
        if not task_ids:
            raise ValueError("task_ids cannot be empty")

        if len(task_ids) > 100:
            raise ValueError("Maximum 100 tasks per reorder operation")

        # Convert to UUIDs
        uuid_list = [UUIDType(task_id) for task_id in task_ids]

        # Fetch all tasks
        query = select(Task).where(
            and_(Task.id.in_(uuid_list), Task.deleted_at.is_(None))
        )
        result = await self.session.execute(query)
        tasks = list(result.scalars().all())

        # Verify all tasks found
        if len(tasks) != len(task_ids):
            raise ValueError(
                f"Found {len(tasks)} tasks but expected {len(task_ids)}. Some tasks may not exist."
            )

        # Verify ownership of all tasks
        for task in tasks:
            if task.user_id != user_id:
                raise PermissionError(
                    f"You don't have permission to reorder task {task.id}"
                )

        # Create a map for quick lookup
        task_map = {str(task.id): task for task in tasks}

        # Update manual_order based on the new order
        now = datetime.now(timezone.utc)
        for index, task_id in enumerate(task_ids):
            task = task_map[task_id]
            task.manual_order = index
            task.updated_at = now
            self.session.add(task)

        # Commit all changes atomically
        await self.session.commit()

        # Refresh all tasks and return in order
        ordered_tasks = []
        for task_id in task_ids:
            task = task_map[task_id]
            await self.session.refresh(task)
            ordered_tasks.append(task)

        return ordered_tasks

    async def get_trash(
        self,
        user_id: str,
        page: int = 1,
        limit: int = 20,
    ) -> TaskListResponse:
        """Get paginated list of soft-deleted tasks (trash view).

        Args:
            user_id: ID of the authenticated user.
            page: Page number (1-indexed, default: 1).
            limit: Items per page (default: 20, max: 100).

        Returns:
            TaskListResponse with deleted tasks, metadata, and pagination info.

        Raises:
            ValueError: If page/limit are invalid.
        """
        # Validate pagination parameters
        if page < 1:
            raise ValueError("Page must be >= 1")
        if limit < 1 or limit > 100:
            raise ValueError("Limit must be between 1 and 100")

        # Build base query with user filtering and deleted tasks only
        filters = [
            Task.user_id == user_id,
            Task.deleted_at.isnot(None),  # Only show soft-deleted tasks
        ]

        # Build count query for pagination
        count_query = select(func.count()).select_from(Task).where(and_(*filters))
        count_result = await self.session.execute(count_query)
        total_items = count_result.scalar_one()

        # Calculate pagination values
        total_pages = (total_items + limit - 1) // limit  # Ceiling division
        has_next = page < total_pages
        has_prev = page > 1

        # Build main query with sorting and pagination
        query = select(Task).where(and_(*filters))

        # Sort by deleted_at (most recently deleted first)
        query = query.order_by(Task.deleted_at.desc())

        # Apply pagination
        offset = (page - 1) * limit
        query = query.offset(offset).limit(limit)

        # Execute query
        result = await self.session.execute(query)
        tasks = result.scalars().all()

        # Get metadata counts
        metadata = await self._get_task_metadata(user_id)

        # Build response
        pagination = PaginationInfo(
            page=page,
            limit=limit,
            total_items=total_items,
            total_pages=total_pages,
            has_next=has_next,
            has_prev=has_prev,
        )

        return TaskListResponse(
            tasks=tasks,  # type: ignore
            metadata=metadata,
            pagination=pagination,
        )

    async def restore_task(self, task_id: str, user_id: str) -> Task:
        """Restore a soft-deleted task by clearing deleted_at timestamp.

        Args:
            task_id: UUID of the task to restore.
            user_id: ID of the authenticated user (for ownership verification).

        Returns:
            Restored Task instance with deleted_at set to None.

        Raises:
            ValueError: If task not found or not in trash.
            PermissionError: If user doesn't own the task.
        """
        from uuid import UUID

        # Fetch the task from trash
        query = select(Task).where(
            and_(Task.id == UUID(task_id), Task.deleted_at.isnot(None))
        )
        result = await self.session.execute(query)
        task = result.scalar_one_or_none()

        if not task:
            raise ValueError(f"Task with ID {task_id} not found in trash")

        # Verify ownership
        if task.user_id != user_id:
            raise PermissionError("You don't have permission to restore this task")

        # Clear deleted_at timestamp
        task.deleted_at = None
        task.updated_at = datetime.now(timezone.utc)

        # Commit changes
        self.session.add(task)
        await self.session.commit()
        await self.session.refresh(task)

        return task

    async def permanent_delete(self, task_id: str, user_id: str) -> None:
        """Permanently delete a task from the database (hard delete).

        Args:
            task_id: UUID of the task to permanently delete.
            user_id: ID of the authenticated user (for ownership verification).

        Raises:
            ValueError: If task not found or not in trash.
            PermissionError: If user doesn't own the task.
        """
        from uuid import UUID

        # Fetch the task from trash
        query = select(Task).where(
            and_(Task.id == UUID(task_id), Task.deleted_at.isnot(None))
        )
        result = await self.session.execute(query)
        task = result.scalar_one_or_none()

        if not task:
            raise ValueError(f"Task with ID {task_id} not found in trash")

        # Verify ownership
        if task.user_id != user_id:
            raise PermissionError("You don't have permission to delete this task")

        # Hard delete from database
        await self.session.delete(task)
        await self.session.commit()

    async def get_tasks_by_due_date(
        self, user_id: str, filter: str | None = None, page: int = 1, limit: int = 20
    ) -> TaskListResponse:
        """Get tasks filtered by due date criteria with timezone handling.

        Args:
            user_id: ID of the user.
            filter: Due date filter (overdue/today/tomorrow/this_week/next_week/no_due_date).
            page: Page number (1-indexed).
            limit: Items per page (max 100).

        Returns:
            TaskListResponse with filtered tasks and pagination info.

        Raises:
            ValueError: If filter is invalid.
        """
        from datetime import timedelta

        # Validate pagination
        if page < 1:
            raise ValueError("Page must be >= 1")
        if limit < 1 or limit > 100:
            raise ValueError("Limit must be between 1 and 100")

        # Get current time in UTC
        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = now.replace(hour=23, minute=59, second=59, microsecond=999999)

        # Base query: active tasks only
        base_query = select(Task).where(
            and_(Task.user_id == user_id, Task.deleted_at.is_(None))
        )

        # Apply due date filter
        if filter == "overdue":
            query = base_query.where(and_(Task.due_date.isnot(None), Task.due_date < today_start))
        elif filter == "today":
            query = base_query.where(and_(Task.due_date >= today_start, Task.due_date <= today_end))
        elif filter == "tomorrow":
            tomorrow_start = today_start + timedelta(days=1)
            tomorrow_end = today_end + timedelta(days=1)
            query = base_query.where(
                and_(Task.due_date >= tomorrow_start, Task.due_date <= tomorrow_end)
            )
        elif filter == "this_week":
            week_end = today_start + timedelta(days=7)
            query = base_query.where(and_(Task.due_date >= today_start, Task.due_date < week_end))
        elif filter == "next_week":
            week_start = today_start + timedelta(days=7)
            week_end = week_start + timedelta(days=7)
            query = base_query.where(and_(Task.due_date >= week_start, Task.due_date < week_end))
        elif filter == "no_due_date":
            query = base_query.where(Task.due_date.is_(None))
        elif filter is None:
            query = base_query  # No filter, return all active tasks
        else:
            raise ValueError(
                f"Invalid filter: {filter}. "
                "Valid options: overdue, today, tomorrow, this_week, next_week, no_due_date"
            )

        # Get total count
        count_query = select(func.count()).select_from(query.subquery())
        total_count_result = await self.session.execute(count_query)
        total_count = total_count_result.scalar_one()

        # Apply pagination
        offset = (page - 1) * limit
        query = query.order_by(Task.due_date.asc().nullslast(), Task.created_at.desc())
        query = query.offset(offset).limit(limit)

        # Execute query
        result = await self.session.execute(query)
        tasks = result.scalars().all()

        # Calculate pagination info
        total_pages = (total_count + limit - 1) // limit if total_count > 0 else 0

        # Get metadata
        metadata = await self._get_task_metadata(user_id)

        return TaskListResponse(
            tasks=[task for task in tasks],
            metadata=metadata,
            pagination=PaginationInfo(
                page=page,
                limit=limit,
                total_items=total_count,
                total_pages=total_pages,
                has_next=page < total_pages,
                has_prev=page > 1,
            ),
        )

    async def update_task_due_date(
        self, task_id: str, user_id: str, due_date: datetime | None
    ) -> Task:
        """Update or remove a task's due date.

        Args:
            task_id: UUID of the task.
            user_id: ID of the user (for permission check).
            due_date: New due date (with timezone) or None to remove.

        Returns:
            Updated Task object.

        Raises:
            ValueError: If task not found.
            PermissionError: If user doesn't own the task.
        """
        from uuid import UUID

        # Fetch task
        query = select(Task).where(
            and_(Task.id == UUID(task_id), Task.deleted_at.is_(None))
        )
        result = await self.session.execute(query)
        task = result.scalar_one_or_none()

        if not task:
            raise ValueError(f"Task with ID {task_id} not found")

        # Verify ownership
        if task.user_id != user_id:
            raise PermissionError("You don't have permission to update this task")

        # Update due date
        task.due_date = due_date
        task.updated_at = datetime.now(timezone.utc)

        await self.session.commit()
        await self.session.refresh(task)

        # Emit reminder event if task has a due date
        if self._event_producer is not None and task.due_date is not None:
            from src.schemas.event_schemas import ReminderEvent, ReminderEventType
            from src.core.events import new_event_id, utcnow
            from src.core.logging import get_request_id
            from src.core.kafka_config import kafka_settings
            from src.schemas.event_schemas import EventMetadata

            reminder_event = ReminderEvent(
                event_id=new_event_id(),
                event_type=ReminderEventType.REMINDER_SCHEDULED,
                task_id=task.id,
                user_id=user_id,
                timestamp=utcnow(),
                scheduled_for=task.due_date,
                data={
                    "task_title": task.title,
                    "task_description": task.description,
                },
                metadata=EventMetadata(
                    correlation_id=get_request_id() or new_event_id(),
                    source="task-service",
                    version=1,
                ),
            )

            await self._event_producer.send_event(
                topic=kafka_settings.REMINDERS_TOPIC,
                key=user_id,
                event=reminder_event,
            )

        return task

    async def get_due_date_stats(self, user_id: str) -> dict:
        """Get statistics for tasks by due date categories.

        Args:
            user_id: ID of the user.

        Returns:
            Dictionary with counts for overdue, due today, due this week, no due date.
        """
        from datetime import timedelta
        from src.schemas.task_schemas import DueDateStatsResponse

        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = now.replace(hour=23, minute=59, second=59, microsecond=999999)
        week_end = today_start + timedelta(days=7)

        # Base query: active tasks only
        base_query = select(func.count()).where(
            and_(Task.user_id == user_id, Task.deleted_at.is_(None))
        )

        # Overdue count
        overdue_query = base_query.where(and_(Task.due_date.isnot(None), Task.due_date < today_start))
        overdue_result = await self.session.execute(overdue_query)
        overdue_count = overdue_result.scalar_one()

        # Due today count
        today_query = base_query.where(and_(Task.due_date >= today_start, Task.due_date <= today_end))
        today_result = await self.session.execute(today_query)
        due_today_count = today_result.scalar_one()

        # Due this week count
        week_query = base_query.where(and_(Task.due_date >= today_start, Task.due_date < week_end))
        week_result = await self.session.execute(week_query)
        due_this_week_count = week_result.scalar_one()

        # No due date count
        no_due_query = base_query.where(Task.due_date.is_(None))
        no_due_result = await self.session.execute(no_due_query)
        no_due_date_count = no_due_result.scalar_one()

        return DueDateStatsResponse(
            overdue_count=overdue_count,
            due_today_count=due_today_count,
            due_this_week_count=due_this_week_count,
            no_due_date_count=no_due_date_count,
        )

    # ============================================================================
    # Search and Quick Filter Methods
    # ============================================================================

    async def search_tasks(
        self,
        user_id: str,
        query: str | None = None,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        tag_ids: list[str] | None = None,
        due_date_from: datetime | None = None,
        due_date_to: datetime | None = None,
        has_due_date: bool | None = None,
        has_notes: bool | None = None,
        page: int = 1,
        limit: int = 20,
    ):
        """Search tasks with combined filters using AND logic.

        Searches across title, description, and notes fields with ILIKE queries.

        Args:
            user_id: ID of the authenticated user.
            query: Search query string (searches title, description, notes).
            status: Filter by task status.
            priority: Filter by task priority.
            tag_ids: List of tag IDs to filter by (tasks with ANY of the tags).
            due_date_from: Filter tasks due after this date.
            due_date_to: Filter tasks due before this date.
            has_due_date: Filter tasks with/without due dates.
            has_notes: Filter tasks with/without notes.
            page: Page number (1-indexed).
            limit: Items per page (max 100).

        Returns:
            SearchResponse with matching tasks, query, and pagination info.
        """
        from src.schemas.search_schemas import SearchResponse

        # Validate pagination
        if page < 1:
            raise ValueError("Page must be >= 1")
        if limit < 1 or limit > 100:
            raise ValueError("Limit must be between 1 and 100")

        # Build base filters
        filters = [
            Task.user_id == user_id,
            Task.deleted_at.is_(None),
        ]

        # Add text search filter (searches title, description, notes with OR)
        if query and query.strip():
            search_term = f"%{query.strip()}%"
            from sqlalchemy import or_
            filters.append(
                or_(
                    Task.title.ilike(search_term),
                    Task.description.ilike(search_term),
                    Task.notes.ilike(search_term),
                )
            )

        # Add status filter
        if status is not None:
            filters.append(Task.status == status)

        # Add priority filter
        if priority is not None:
            filters.append(Task.priority == priority)

        # Add due date range filters
        if due_date_from is not None:
            filters.append(Task.due_date >= due_date_from)

        if due_date_to is not None:
            filters.append(Task.due_date <= due_date_to)

        # Add has_due_date filter
        if has_due_date is not None:
            if has_due_date:
                filters.append(Task.due_date.isnot(None))
            else:
                filters.append(Task.due_date.is_(None))

        # Add has_notes filter
        if has_notes is not None:
            if has_notes:
                filters.append(Task.notes.isnot(None))
                filters.append(Task.notes != "")
            else:
                from sqlalchemy import or_
                filters.append(
                    or_(Task.notes.is_(None), Task.notes == "")
                )

        # Add tag filter (tasks with ANY of the specified tags)
        if tag_ids is not None and len(tag_ids) > 0:
            tag_uuids = [UUID(tag_id) for tag_id in tag_ids]
            tag_subquery = (
                select(TaskTag.task_id)
                .where(TaskTag.tag_id.in_(tag_uuids))
                .distinct()
            )
            filters.append(Task.id.in_(tag_subquery))

        # Build count query
        count_query = select(func.count()).select_from(Task).where(and_(*filters))
        count_result = await self.session.execute(count_query)
        total_results = count_result.scalar_one()

        # Calculate pagination
        total_pages = (total_results + limit - 1) // limit
        has_next = page < total_pages
        has_prev = page > 1

        # Build main query with sorting and pagination
        main_query = select(Task).where(and_(*filters))

        # Eager load tags and subtasks
        main_query = main_query.options(
            selectinload(Task.task_tags).selectinload(TaskTag.tag),
            selectinload(Task.subtasks)
        )

        # Sort by relevance (if search query) or by created_at
        main_query = main_query.order_by(Task.created_at.desc())

        # Apply pagination
        offset = (page - 1) * limit
        main_query = main_query.offset(offset).limit(limit)

        # Execute query
        result = await self.session.execute(main_query)
        tasks = result.scalars().all()

        # Convert to response format
        task_responses = [TaskResponse.from_task(task) for task in tasks]

        # Get metadata
        metadata = await self._get_task_metadata(user_id)

        return SearchResponse(
            tasks=task_responses,
            query=query,
            total_results=total_results,
            metadata=metadata,
            pagination=PaginationInfo(
                page=page,
                limit=limit,
                total_items=total_results,
                total_pages=total_pages,
                has_next=has_next,
                has_prev=has_prev,
            ),
        )

    async def get_autocomplete_suggestions(
        self,
        user_id: str,
        query: str,
        limit: int = 5,
    ):
        """Get autocomplete suggestions for task search.

        Returns task titles that match the query prefix.

        Args:
            user_id: ID of the authenticated user.
            query: Search query prefix.
            limit: Maximum number of suggestions (default 5, max 10).

        Returns:
            List of AutocompleteSuggestion objects.
        """
        from src.schemas.search_schemas import AutocompleteSuggestion

        if not query or not query.strip():
            return []

        search_term = f"%{query.strip()}%"

        # Query for matching task titles
        search_query = (
            select(Task)
            .where(
                and_(
                    Task.user_id == user_id,
                    Task.deleted_at.is_(None),
                    Task.title.ilike(search_term),
                )
            )
            .order_by(Task.updated_at.desc())
            .limit(min(limit, 10))
        )

        result = await self.session.execute(search_query)
        tasks = result.scalars().all()

        return [
            AutocompleteSuggestion(
                id=str(task.id),
                title=task.title,
                status=task.status.value if hasattr(task.status, 'value') else str(task.status),
            )
            for task in tasks
        ]

    async def get_quick_filter_counts(self, user_id: str) -> dict:
        """Get counts for quick filter options.

        Returns counts for: Today, This Week, High Priority, Overdue.

        Args:
            user_id: ID of the authenticated user.

        Returns:
            Dictionary with filter counts.
        """
        from datetime import timedelta

        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = now.replace(hour=23, minute=59, second=59, microsecond=999999)
        week_end = today_start + timedelta(days=7)

        # Base conditions: active tasks only
        base_conditions = and_(Task.user_id == user_id, Task.deleted_at.is_(None))

        # Today count (due date is today)
        today_query = select(func.count()).where(
            and_(
                base_conditions,
                Task.due_date >= today_start,
                Task.due_date <= today_end,
            )
        )
        today_result = await self.session.execute(today_query)
        today_count = today_result.scalar_one()

        # This week count (due date within 7 days)
        week_query = select(func.count()).where(
            and_(
                base_conditions,
                Task.due_date >= today_start,
                Task.due_date < week_end,
            )
        )
        week_result = await self.session.execute(week_query)
        week_count = week_result.scalar_one()

        # High priority count
        high_priority_query = select(func.count()).where(
            and_(
                base_conditions,
                Task.priority == TaskPriority.HIGH,
            )
        )
        high_priority_result = await self.session.execute(high_priority_query)
        high_priority_count = high_priority_result.scalar_one()

        # Overdue count (due date before today)
        overdue_query = select(func.count()).where(
            and_(
                base_conditions,
                Task.due_date.isnot(None),
                Task.due_date < today_start,
                Task.status != TaskStatus.COMPLETED,
            )
        )
        overdue_result = await self.session.execute(overdue_query)
        overdue_count = overdue_result.scalar_one()

        return {
            "today": today_count,
            "this_week": week_count,
            "high_priority": high_priority_count,
            "overdue": overdue_count,
        }

    # ============================================================================
    # Analytics Methods
    # ============================================================================

    async def get_analytics_stats(self, user_id: str):
        """Get dashboard analytics stats.

        Returns counts for pending, completed today, overdue, and total tasks.

        Args:
            user_id: ID of the authenticated user.

        Returns:
            AnalyticsStatsResponse with count statistics.
        """
        from datetime import timedelta
        from src.schemas.task_schemas import AnalyticsStatsResponse

        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = now.replace(hour=23, minute=59, second=59, microsecond=999999)

        # Base conditions: active tasks only
        base_conditions = and_(Task.user_id == user_id, Task.deleted_at.is_(None))

        # Pending count
        pending_query = select(func.count()).where(
            and_(base_conditions, Task.status == TaskStatus.PENDING)
        )
        pending_result = await self.session.execute(pending_query)
        pending_count = pending_result.scalar_one()

        # Completed today count
        completed_today_query = select(func.count()).where(
            and_(
                base_conditions,
                Task.status == TaskStatus.COMPLETED,
                Task.completed_at >= today_start,
                Task.completed_at <= today_end,
            )
        )
        completed_today_result = await self.session.execute(completed_today_query)
        completed_today_count = completed_today_result.scalar_one()

        # Overdue count (due before today, not completed)
        overdue_query = select(func.count()).where(
            and_(
                base_conditions,
                Task.due_date.isnot(None),
                Task.due_date < today_start,
                Task.status != TaskStatus.COMPLETED,
            )
        )
        overdue_result = await self.session.execute(overdue_query)
        overdue_count = overdue_result.scalar_one()

        # Total active tasks count
        total_query = select(func.count()).where(base_conditions)
        total_result = await self.session.execute(total_query)
        total_count = total_result.scalar_one()

        return AnalyticsStatsResponse(
            pending_count=pending_count,
            completed_today_count=completed_today_count,
            overdue_count=overdue_count,
            total_count=total_count,
        )

    async def get_completion_trend(self, user_id: str, days: int = 7):
        """Get completion trend over the specified number of days.

        Returns daily completed and created task counts.

        Args:
            user_id: ID of the authenticated user.
            days: Number of days to include (default 7, max 30).

        Returns:
            CompletionTrendResponse with daily data points.
        """
        from datetime import timedelta
        from src.schemas.task_schemas import CompletionTrendResponse, CompletionTrendDataPoint

        # Validate days parameter
        days = max(1, min(days, 30))

        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

        data_points = []

        # Generate data for each day
        for day_offset in range(days - 1, -1, -1):
            day_start = today_start - timedelta(days=day_offset)
            day_end = day_start + timedelta(days=1)

            # Base conditions: active tasks only
            base_conditions = and_(Task.user_id == user_id, Task.deleted_at.is_(None))

            # Completed on this day
            completed_query = select(func.count()).where(
                and_(
                    base_conditions,
                    Task.completed_at >= day_start,
                    Task.completed_at < day_end,
                )
            )
            completed_result = await self.session.execute(completed_query)
            completed_count = completed_result.scalar_one()

            # Created on this day
            created_query = select(func.count()).where(
                and_(
                    base_conditions,
                    Task.created_at >= day_start,
                    Task.created_at < day_end,
                )
            )
            created_result = await self.session.execute(created_query)
            created_count = created_result.scalar_one()

            data_points.append(
                CompletionTrendDataPoint(
                    date=day_start.strftime("%Y-%m-%d"),
                    completed=completed_count,
                    created=created_count,
                )
            )

        return CompletionTrendResponse(data=data_points, days=days)

    async def get_priority_breakdown(self, user_id: str):
        """Get task breakdown by priority.

        Returns count and percentage for each priority level.

        Args:
            user_id: ID of the authenticated user.

        Returns:
            PriorityBreakdownResponse with priority distribution.
        """
        from src.schemas.task_schemas import PriorityBreakdownResponse, PriorityBreakdownItem

        # Base conditions: active tasks only
        base_conditions = and_(Task.user_id == user_id, Task.deleted_at.is_(None))

        # Count by priority
        priority_counts = {}
        for priority in [TaskPriority.LOW, TaskPriority.MEDIUM, TaskPriority.HIGH]:
            query = select(func.count()).where(
                and_(base_conditions, Task.priority == priority)
            )
            result = await self.session.execute(query)
            priority_counts[priority.value] = result.scalar_one()

        # Calculate total and percentages
        total = sum(priority_counts.values())

        data = []
        for priority_value, count in priority_counts.items():
            percentage = (count / total * 100) if total > 0 else 0
            data.append(
                PriorityBreakdownItem(
                    priority=priority_value,
                    count=count,
                    percentage=round(percentage, 1),
                )
            )

        return PriorityBreakdownResponse(data=data, total=total)
