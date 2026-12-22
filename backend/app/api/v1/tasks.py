"""Task lifecycle, plan approval, execution, diff/report/events, and audit endpoints."""

from fastapi import APIRouter, Depends, Header, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, ValidationError
from app.core.security import (
    check_idempotency,
    get_current_user,
    record_audit_event,
    require_role,
    save_idempotency,
)
from app.db import (
    AuditEvent,
    Patch,
    Plan,
    QualityResult,
    Report,
    Repository,
    Snapshot,
    Task,
    TaskEvent,
    TestRun,
    ToolCall,
    User,
    get_db,
)
from app.indexing.indexer import index_repository
from app.orchestrator.pipeline import approve_final_task, execute_approved_task
from app.orchestrator.state_machine import TERMINAL_STATES, TaskState, transition_task
from app.planner.service import approve_task_plan, create_task_plan

router = APIRouter(tags=["tasks"])


class CreateTaskRequest(BaseModel):
    repository_id: str
    title: str = Field(min_length=3, max_length=255)
    description: str = Field(min_length=5, max_length=10_000)
    target_branch: str | None = None
    max_repair_attempts: int = Field(default=3, ge=0, le=5)


def _get_authorized_task(db: Session, task_id: str, user: User) -> Task:
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise NotFoundError(f"Task {task_id} not found")
    repo = db.query(Repository).filter(Repository.id == task.repository_id).first()
    if user.role != "admin" and repo and repo.owner_id != user.id:
        raise AuthorizationError("Access denied to task")
    return task


def _task_dict(t: Task) -> dict[str, object]:
    return {
        "id": t.id,
        "repository_id": t.repository_id,
        "snapshot_id": t.snapshot_id,
        "title": t.title,
        "description": t.description,
        "target_branch": t.target_branch,
        "status": t.status,
        "repair_attempts_used": t.repair_attempts_used,
        "max_repair_attempts": t.max_repair_attempts,
        "tokens_used": t.tokens_used,
        "max_tokens_budget": t.max_tokens_budget,
        "cost_usd": t.cost_usd,
        "max_cost_usd": t.max_cost_usd,
        "latency_ms": t.latency_ms,
        "human_approved": t.human_approved,
        "error_message": t.error_message,
        "created_at": t.created_at.isoformat(),
        "updated_at": t.updated_at.isoformat(),
    }


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
def create_task(
    req: CreateTaskRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("developer", "admin")),
) -> dict[str, object]:
    payload_dict = req.model_dump()
    cached = check_idempotency(db, idempotency_key, "POST:/api/v1/tasks", payload_dict)
    if cached is not None:
        return cached

    repo = db.query(Repository).filter(Repository.id == req.repository_id).first()
    if not repo:
        raise NotFoundError(f"Repository {req.repository_id} not found")
    if user.role != "admin" and repo.owner_id != user.id:
        raise AuthorizationError("Access denied to repository")

    branch = req.target_branch or repo.default_branch
    task = Task(
        repository_id=repo.id,
        created_by_id=user.id,
        title=req.title,
        description=req.description,
        target_branch=branch,
        max_repair_attempts=req.max_repair_attempts,
        idempotency_key=idempotency_key,
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    transition_task(db, task, TaskState.VALIDATED, "Repository and task parameters validated")
    snap = index_repository(db, repo, branch=branch)
    task.snapshot_id = snap.id
    db.commit()
    transition_task(db, task, TaskState.INDEXED, f"Indexed commit {snap.commit_sha[:10]}")

    plan = create_task_plan(db, task, repo, snap)
    record_audit_event(db, actor_id=user.id, action="task.created", resource_type="task", resource_id=task.id)

    body: dict[str, object] = {
        "task": _task_dict(task),
        "plan": {
            "id": plan.id,
            "version": plan.version,
            "summary": plan.summary,
            "steps": plan.steps_json,
            "target_files": plan.target_files_json,
            "risks": plan.risks_json,
            "citations": plan.citations_json,
            "approved": plan.approved,
        },
    }
    save_idempotency(db, idempotency_key, "POST:/api/v1/tasks", payload_dict, 201, body)
    return body


@router.get("/tasks")
def list_tasks(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    repository_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    q = db.query(Task)
    if user.role != "admin":
        q = q.join(Repository, Task.repository_id == Repository.id).filter(Repository.owner_id == user.id)
    if repository_id:
        q = q.filter(Task.repository_id == repository_id)
    total = q.count()
    items = q.order_by(Task.created_at.desc()).offset(offset).limit(limit).all()
    return {"items": [_task_dict(t) for t in items], "total": total, "limit": limit, "offset": offset}


@router.get("/tasks/{task_id}")
def get_task(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    task = _get_authorized_task(db, task_id, user)
    plan = db.query(Plan).filter(Plan.task_id == task.id).order_by(Plan.version.desc()).first()
    return {
        "task": _task_dict(task),
        "plan": (
            {
                "id": plan.id,
                "version": plan.version,
                "summary": plan.summary,
                "steps": plan.steps_json,
                "target_files": plan.target_files_json,
                "risks": plan.risks_json,
                "citations": plan.citations_json,
                "approved": plan.approved,
            }
            if plan
            else None
        ),
    }


@router.post("/tasks/{task_id}/plan/approve")
def approve_plan_endpoint(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("developer", "admin")),
) -> dict[str, object]:
    task = _get_authorized_task(db, task_id, user)
    plan = approve_task_plan(db, task, user.id)
    record_audit_event(db, actor_id=user.id, action="task.plan_approved", resource_type="task", resource_id=task.id)
    return {"task_status": task.status, "plan_id": plan.id, "approved": plan.approved}


@router.post("/tasks/{task_id}/execute")
def execute_task_endpoint(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("developer", "admin")),
) -> dict[str, object]:
    task = _get_authorized_task(db, task_id, user)
    repo = db.query(Repository).filter(Repository.id == task.repository_id).first()
    snap = db.query(Snapshot).filter(Snapshot.id == task.snapshot_id).first()
    if not repo or not snap:
        raise ValidationError("Task repository or snapshot missing")
    updated = execute_approved_task(db, task, repo, snap)
    record_audit_event(db, actor_id=user.id, action="task.executed", resource_type="task", resource_id=task.id)
    return _task_dict(updated)


@router.post("/tasks/{task_id}/approve")
def approve_task_endpoint(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("developer", "admin")),
) -> dict[str, object]:
    task = _get_authorized_task(db, task_id, user)
    updated = approve_final_task(db, task, user.id)
    record_audit_event(db, actor_id=user.id, action="task.human_approved", resource_type="task", resource_id=task.id)
    return _task_dict(updated)


@router.post("/tasks/{task_id}/cancel")
def cancel_task_endpoint(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("developer", "admin")),
) -> dict[str, object]:
    task = _get_authorized_task(db, task_id, user)
    if TaskState(task.status) in TERMINAL_STATES:
        raise ValidationError(f"Task {task.id} is already in terminal state {task.status}")
    task.cancel_requested = True
    transition_task(db, task, TaskState.CANCELLED, "Cancelled by user")
    record_audit_event(db, actor_id=user.id, action="task.cancelled", resource_type="task", resource_id=task.id)
    return _task_dict(task)


@router.post("/tasks/{task_id}/retry")
def retry_task_endpoint(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("developer", "admin")),
) -> dict[str, object]:
    task = _get_authorized_task(db, task_id, user)
    if task.status not in (TaskState.FAILED.value, TaskState.TIMED_OUT.value):
        raise ValidationError(f"Only FAILED or TIMED_OUT tasks can be retried (got {task.status})")
    task.cancel_requested = False
    task.error_message = None
    task.repair_attempts_used = 0
    transition_task(db, task, TaskState.CREATED, "Task reset for retry")
    repo = db.query(Repository).filter(Repository.id == task.repository_id).first()
    snap = db.query(Snapshot).filter(Snapshot.id == task.snapshot_id).first()
    if repo and snap:
        transition_task(db, task, TaskState.VALIDATED, "Re-validated")
        transition_task(db, task, TaskState.INDEXED, "Using snapshot")
        create_task_plan(db, task, repo, snap)
    record_audit_event(db, actor_id=user.id, action="task.retried", resource_type="task", resource_id=task.id)
    return _task_dict(task)


@router.get("/tasks/{task_id}/diff")
def get_task_diff(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    task = _get_authorized_task(db, task_id, user)
    patches = db.query(Patch).filter(Patch.task_id == task.id).order_by(Patch.created_at.desc()).all()
    latest = patches[0] if patches else None
    return {
        "task_id": task.id,
        "latest_patch": (
            {
                "id": latest.id,
                "patch_hash": latest.patch_hash,
                "unified_diff": latest.unified_diff,
                "files_changed": latest.files_changed_json,
                "lines_added": latest.lines_added,
                "lines_removed": latest.lines_removed,
                "validation_status": latest.validation_status,
                "validation_errors": latest.validation_errors_json,
                "applied": latest.applied,
                "rolled_back": latest.rolled_back,
            }
            if latest
            else None
        ),
        "patch_count": len(patches),
    }


@router.get("/tasks/{task_id}/report")
def get_task_report(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    task = _get_authorized_task(db, task_id, user)
    report = db.query(Report).filter(Report.task_id == task.id).order_by(Report.created_at.desc()).first()
    gates = db.query(QualityResult).filter(QualityResult.task_id == task.id).all()
    tests = db.query(TestRun).filter(TestRun.task_id == task.id).all()
    return {
        "task_id": task.id,
        "report": (
            {
                "id": report.id,
                "summary": report.summary,
                "recommendation": report.recommendation,
                "markdown_body": report.markdown_body,
                "evidence": report.evidence_json,
            }
            if report
            else None
        ),
        "quality_results": [
            {"gate": g.gate_name, "status": g.status, "summary": g.summary, "details": g.details_json}
            for g in gates
        ],
        "test_runs": [
            {"command": tr.command, "status": tr.status, "exit_code": tr.exit_code, "duration_ms": tr.duration_ms}
            for tr in tests
        ],
    }


@router.get("/tasks/{task_id}/events")
def get_task_events(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    task = _get_authorized_task(db, task_id, user)
    events = db.query(TaskEvent).filter(TaskEvent.task_id == task.id).order_by(TaskEvent.created_at.asc()).all()
    return {
        "task_id": task.id,
        "items": [
            {
                "id": e.id,
                "from_state": e.from_state,
                "to_state": e.to_state,
                "message": e.message,
                "created_at": e.created_at.isoformat(),
            }
            for e in events
        ],
    }


@router.get("/tasks/{task_id}/tool-calls")
def get_task_tool_calls(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    task = _get_authorized_task(db, task_id, user)
    calls = db.query(ToolCall).filter(ToolCall.task_id == task.id).order_by(ToolCall.created_at.asc()).all()
    return {
        "task_id": task.id,
        "items": [
            {
                "id": c.id,
                "tool_name": c.tool_name,
                "arguments": c.arguments_json,
                "result_summary": c.result_summary,
                "status": c.status,
                "latency_ms": c.latency_ms,
                "created_at": c.created_at.isoformat(),
            }
            for c in calls
        ],
    }


@router.get("/audit-events")
def list_audit_events(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "developer")),
) -> dict[str, object]:
    q = db.query(AuditEvent)
    if user.role != "admin":
        q = q.filter(AuditEvent.actor_id == user.id)
    total = q.count()
    items = q.order_by(AuditEvent.created_at.desc()).offset(offset).limit(limit).all()
    return {
        "total": total,
        "items": [
            {
                "id": a.id,
                "actor_id": a.actor_id,
                "action": a.action,
                "resource_type": a.resource_type,
                "resource_id": a.resource_id,
                "outcome": a.outcome,
                "created_at": a.created_at.isoformat(),
            }
            for a in items
        ],
    }
