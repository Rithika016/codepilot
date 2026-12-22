"""Explicit persisted task state machine."""

from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import StateTransitionError
from app.db import Task, TaskEvent


class TaskState(StrEnum):
    CREATED = "CREATED"
    VALIDATED = "VALIDATED"
    INDEXED = "INDEXED"
    ANALYZED = "ANALYZED"
    PLAN_READY = "PLAN_READY"
    PLAN_APPROVED = "PLAN_APPROVED"
    PATCH_GENERATED = "PATCH_GENERATED"
    PATCH_VALIDATED = "PATCH_VALIDATED"
    PATCH_APPLIED = "PATCH_APPLIED"
    TESTING = "TESTING"
    FAILURE_ANALYSIS = "FAILURE_ANALYSIS"
    REPAIRING = "REPAIRING"
    REVIEW_READY = "REVIEW_READY"
    HUMAN_APPROVAL = "HUMAN_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    SECURITY_REJECTED = "SECURITY_REJECTED"


TERMINAL_STATES: frozenset[TaskState] = frozenset({
    TaskState.COMPLETED,
    TaskState.FAILED,
    TaskState.CANCELLED,
    TaskState.TIMED_OUT,
    TaskState.SECURITY_REJECTED,
})

_ABORT_STATES: frozenset[TaskState] = frozenset({
    TaskState.FAILED,
    TaskState.CANCELLED,
    TaskState.TIMED_OUT,
    TaskState.SECURITY_REJECTED,
})

ALLOWED_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    TaskState.CREATED: frozenset({TaskState.VALIDATED, *_ABORT_STATES}),
    TaskState.VALIDATED: frozenset({TaskState.INDEXED, *_ABORT_STATES}),
    TaskState.INDEXED: frozenset({TaskState.ANALYZED, *_ABORT_STATES}),
    TaskState.ANALYZED: frozenset({TaskState.PLAN_READY, *_ABORT_STATES}),
    TaskState.PLAN_READY: frozenset({TaskState.PLAN_APPROVED, *_ABORT_STATES}),
    TaskState.PLAN_APPROVED: frozenset({TaskState.PATCH_GENERATED, *_ABORT_STATES}),
    TaskState.PATCH_GENERATED: frozenset({TaskState.PATCH_VALIDATED, *_ABORT_STATES}),
    TaskState.PATCH_VALIDATED: frozenset({TaskState.PATCH_APPLIED, *_ABORT_STATES}),
    TaskState.PATCH_APPLIED: frozenset({TaskState.TESTING, *_ABORT_STATES}),
    TaskState.TESTING: frozenset({TaskState.REVIEW_READY, TaskState.FAILURE_ANALYSIS, *_ABORT_STATES}),
    TaskState.FAILURE_ANALYSIS: frozenset({TaskState.REPAIRING, *_ABORT_STATES}),
    TaskState.REPAIRING: frozenset({TaskState.PATCH_GENERATED, *_ABORT_STATES}),
    TaskState.REVIEW_READY: frozenset({TaskState.HUMAN_APPROVAL, *_ABORT_STATES}),
    TaskState.HUMAN_APPROVAL: frozenset({TaskState.COMPLETED, *_ABORT_STATES}),
    TaskState.COMPLETED: frozenset(),
    TaskState.FAILED: frozenset({TaskState.CREATED}),
    TaskState.CANCELLED: frozenset(),
    TaskState.TIMED_OUT: frozenset({TaskState.CREATED}),
    TaskState.SECURITY_REJECTED: frozenset(),
}


def transition_task(
    db: Session,
    task: Task,
    to_state: TaskState,
    message: str = "",
    metadata: dict[str, Any] | None = None,
) -> Task:
    """Validate and persist a task state transition with an audit TaskEvent."""
    current = TaskState(task.status)
    allowed = ALLOWED_TRANSITIONS.get(current, frozenset())
    if to_state not in allowed:
        raise StateTransitionError(
            f"Cannot transition task {task.id} from {current.value} to {to_state.value}"
        )

    task.status = to_state.value
    event = TaskEvent(
        task_id=task.id,
        from_state=current.value,
        to_state=to_state.value,
        message=message,
        metadata_json=metadata or {},
    )
    db.add(event)
    db.commit()
    db.refresh(task)
    return task
