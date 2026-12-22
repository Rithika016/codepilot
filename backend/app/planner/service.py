"""Structured task planning service."""

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError
from app.db import Plan, Repository, Snapshot, Task
from app.llm.provider import check_and_record_budget, get_llm_provider
from app.orchestrator.state_machine import TaskState, transition_task
from app.retrieval.searcher import retrieve_context
from app.tools.registry import TypedToolRunner


def create_task_plan(db: Session, task: Task, repo: Repository, snapshot: Snapshot) -> Plan:
    """Retrieve context, inspect files via typed tools, generate & persist structured Plan."""
    mirror_path = Path(repo.local_mirror_path or "")
    snippets = retrieve_context(
        db,
        snapshot,
        mirror_path,
        f"{task.title} {task.description}",
        max_tokens=3000,
        top_k=6,
    )
    tool_runner = TypedToolRunner(db, task.id, None, mirror_path)
    if snippets:
        tool_runner.execute(
            "read_file_range",
            {
                "file_path": snippets[0].file_path,
                "start_line": snippets[0].start_line,
                "end_line": min(snippets[0].end_line, snippets[0].start_line + 40),
            },
        )

    transition_task(db, task, TaskState.ANALYZED, "Context retrieved and analyzed")

    provider = get_llm_provider()
    snippet_dicts = [
        {
            "file_path": s.file_path,
            "start_line": s.start_line,
            "end_line": s.end_line,
            "content": s.content,
        }
        for s in snippets
    ]
    plan_out, usage = provider.generate_plan(task.title, task.description, snippet_dicts)
    check_and_record_budget(task, usage)

    version = db.query(Plan).filter(Plan.task_id == task.id).count() + 1
    plan = Plan(
        task_id=task.id,
        version=version,
        summary=plan_out.summary,
        steps_json=[s.model_dump() for s in plan_out.steps],
        target_files_json=plan_out.target_files,
        risks_json=plan_out.risks,
        citations_json=plan_out.citations,
        model_name=usage.model_name,
        prompt_version=usage.prompt_version,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)

    transition_task(db, task, TaskState.PLAN_READY, f"Plan v{version} ready for approval")
    return plan


def approve_task_plan(db: Session, task: Task, approver_id: str) -> Plan:
    """Approve the latest plan for a task and transition to PLAN_APPROVED."""
    plan = (
        db.query(Plan)
        .filter(Plan.task_id == task.id)
        .order_by(Plan.version.desc())
        .first()
    )
    if not plan:
        raise NotFoundError(f"No plan found for task {task.id}")
    if task.status != TaskState.PLAN_READY.value:
        raise AuthorizationError(f"Task {task.id} is in state {task.status}, not PLAN_READY")

    plan.approved = True
    plan.approved_by_id = approver_id
    plan.approved_at = datetime.now(UTC)
    db.commit()
    transition_task(db, task, TaskState.PLAN_APPROVED, "Plan approved by human reviewer")
    return plan
