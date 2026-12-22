"""End-to-end task execution & bounded repair controller."""

import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BudgetExceededError, SecurityViolationError, ValidationError
from app.db import Attempt, Patch, Plan, QualityResult, Repository, Snapshot, Task
from app.ingestion.git_safe import create_isolated_worktree, remove_worktree
from app.llm.provider import check_and_record_budget, get_llm_provider
from app.observability.metrics import (
    REPAIR_ATTEMPTS_TOTAL,
    SECURITY_REJECTIONS_TOTAL,
    TASK_LATENCY_SECONDS,
    TASKS_TOTAL,
    TOKENS_USED_TOTAL,
)
from app.orchestrator.state_machine import TaskState, transition_task
from app.patching.engine import apply_patch, rollback_patch, validate_patch
from app.quality.engine import run_quality_gates
from app.reporting.service import generate_review_report

_CRITICAL_GATES = frozenset({"patch_validation", "syntax", "tests", "security"})


def execute_approved_task(db: Session, task: Task, repo: Repository, snapshot: Snapshot) -> Task:
    """Execute an approved plan in an isolated worktree with bounded repair."""
    settings = get_settings()
    if task.status != TaskState.PLAN_APPROVED.value:
        raise ValidationError(f"Task {task.id} must be in PLAN_APPROVED state to execute (got {task.status})")

    plan = db.query(Plan).filter(Plan.task_id == task.id).order_by(Plan.version.desc()).first()
    if not plan or not plan.approved:
        raise ValidationError("Task has no approved plan")

    mirror_dir = Path(repo.local_mirror_path or "")
    worktree_dir = Path(settings.worktrees_base_dir) / task.id
    create_isolated_worktree(mirror_dir, snapshot.commit_sha, worktree_dir)

    provider = get_llm_provider()
    seen_patch_hashes: set[str] = set()
    failure_feedback: str | None = None
    t_start = time.perf_counter()

    try:
        attempt_num = 0
        while True:
            db.refresh(task)
            if task.cancel_requested:
                transition_task(db, task, TaskState.CANCELLED, "Task cancelled before attempt")
                TASKS_TOTAL.labels(status=TaskState.CANCELLED.value).inc()
                return task

            if time.perf_counter() - t_start > task.timeout_seconds:
                transition_task(db, task, TaskState.TIMED_OUT, "Task execution timeout exceeded")
                TASKS_TOTAL.labels(status=TaskState.TIMED_OUT.value).inc()
                return task

            attempt_num += 1
            kind = "initial" if attempt_num == 1 else "repair"
            attempt = Attempt(
                task_id=task.id,
                attempt_number=attempt_num,
                kind=kind,
                status="RUNNING",
                model_name=getattr(provider, "model_name", "mock"),
                prompt_version=getattr(provider, "prompt_version", "v1"),
            )
            db.add(attempt)
            db.commit()
            db.refresh(attempt)

            # Read target files from isolated worktree
            file_contents: dict[str, str] = {}
            for rel in plan.target_files_json:
                fpath = worktree_dir / rel
                if fpath.is_file():
                    file_contents[rel] = fpath.read_text(encoding="utf-8", errors="ignore")

            a_start = time.perf_counter()
            patch_out, usage = provider.generate_patch(
                task.description,
                plan.summary,
                file_contents,
                failure_feedback=failure_feedback,
            )
            check_and_record_budget(task, usage)
            TOKENS_USED_TOTAL.inc(usage.tokens_input + usage.tokens_output)
            attempt.tokens_input = usage.tokens_input
            attempt.tokens_output = usage.tokens_output
            attempt.cost_usd = usage.cost_usd
            attempt.latency_ms = int((time.perf_counter() - a_start) * 1000)
            db.commit()

            transition_task(db, task, TaskState.PATCH_GENERATED, f"Patch generated (attempt {attempt_num})")

            val_report = validate_patch(patch_out.unified_diff, worktree_dir)
            patch_row = Patch(
                task_id=task.id,
                attempt_id=attempt.id,
                patch_hash=val_report.patch_hash,
                unified_diff=patch_out.unified_diff,
                files_changed_json=val_report.files_changed,
                lines_added=val_report.lines_added,
                lines_removed=val_report.lines_removed,
                validation_status="VALID" if val_report.valid else "INVALID",
                validation_errors_json=val_report.errors,
            )
            db.add(patch_row)
            db.commit()

            if val_report.patch_hash in seen_patch_hashes:
                attempt.status = "FAILED"
                db.commit()
                task.error_message = "Stopped: repeated identical patch detected"
                transition_task(db, task, TaskState.FAILED, task.error_message)
                TASKS_TOTAL.labels(status=TaskState.FAILED.value).inc()
                return task
            seen_patch_hashes.add(val_report.patch_hash)

            if not val_report.valid:
                attempt.status = "FAILED"
                db.commit()
                failure_feedback = "; ".join(val_report.errors)
                transition_task(db, task, TaskState.PATCH_VALIDATED, "Patch validation recorded errors")
                # Fall through to failure analysis / repair
                failed_gates = [QualityResult(task_id=task.id, attempt_id=attempt.id, gate_name="patch_validation", status="FAIL", summary=failure_feedback)]
                db.add_all(failed_gates)
                db.commit()
            else:
                transition_task(db, task, TaskState.PATCH_VALIDATED, "Patch validated")
                apply_patch(patch_out.unified_diff, worktree_dir)
                patch_row.applied = True
                db.commit()
                transition_task(db, task, TaskState.PATCH_APPLIED, "Patch applied to isolated worktree")
                transition_task(db, task, TaskState.TESTING, "Running sandboxed quality gates")
                gates = run_quality_gates(db, task.id, attempt.id, worktree_dir, val_report)
                failed_gates = [
                    g for g in gates if g.gate_name in _CRITICAL_GATES and g.status in ("FAIL", "ERROR", "TIMEOUT")
                ]

            if not failed_gates:
                attempt.status = "SUCCEEDED"
                db.commit()
                transition_task(db, task, TaskState.REVIEW_READY, "All critical quality gates passed")
                generate_review_report(db, task)
                transition_task(db, task, TaskState.HUMAN_APPROVAL, "Awaiting human approval")
                task.latency_ms = int((time.perf_counter() - t_start) * 1000)
                db.commit()
                TASK_LATENCY_SECONDS.observe(task.latency_ms / 1000.0)
                return task

            # Failure path -> bounded repair
            if task.status != TaskState.TESTING.value:
                transition_task(db, task, TaskState.PATCH_APPLIED, "Skipped apply due to validation error")
                transition_task(db, task, TaskState.TESTING, "Quality gates evaluated")

            failure_summary = "; ".join(f"{g.gate_name}={g.status}: {g.summary}" for g in failed_gates)
            transition_task(db, task, TaskState.FAILURE_ANALYSIS, failure_summary)
            diag, diag_usage = provider.diagnose_failure(task.description, failure_summary, patch_out.unified_diff)
            check_and_record_budget(task, diag_usage)
            attempt.diagnosis = f"{diag.root_cause} | {diag.fix_strategy}"
            attempt.status = "FAILED"
            db.commit()

            if task.repair_attempts_used >= task.max_repair_attempts:
                task.error_message = f"Max repair attempts ({task.max_repair_attempts}) exhausted: {failure_summary}"
                generate_review_report(db, task)
                transition_task(db, task, TaskState.FAILED, task.error_message)
                TASKS_TOTAL.labels(status=TaskState.FAILED.value).inc()
                return task

            task.repair_attempts_used += 1
            REPAIR_ATTEMPTS_TOTAL.inc()
            db.commit()
            rollback_patch(worktree_dir)
            if patch_row.applied:
                patch_row.rolled_back = True
                db.commit()
            failure_feedback = f"{diag.root_cause}\n{diag.fix_strategy}\n{failure_summary}"
            transition_task(db, task, TaskState.REPAIRING, f"Starting repair attempt {task.repair_attempts_used}")

    except SecurityViolationError as exc:
        SECURITY_REJECTIONS_TOTAL.labels(reason="security_violation").inc()
        task.error_message = exc.message
        transition_task(db, task, TaskState.SECURITY_REJECTED, exc.message)
        TASKS_TOTAL.labels(status=TaskState.SECURITY_REJECTED.value).inc()
        return task
    except BudgetExceededError as exc:
        task.error_message = exc.message
        transition_task(db, task, TaskState.FAILED, exc.message)
        TASKS_TOTAL.labels(status=TaskState.FAILED.value).inc()
        return task
    finally:
        remove_worktree(mirror_dir, worktree_dir)


def approve_final_task(db: Session, task: Task, approver_id: str) -> Task:
    """Human approval gate transitioning HUMAN_APPROVAL -> COMPLETED."""
    if task.status != TaskState.HUMAN_APPROVAL.value:
        raise ValidationError(f"Task {task.id} must be in HUMAN_APPROVAL state (got {task.status})")
    task.human_approved = True
    task.approved_by_id = approver_id
    task.approved_at = datetime.now(UTC)
    db.commit()
    transition_task(db, task, TaskState.COMPLETED, "Approved and completed by human reviewer")
    TASKS_TOTAL.labels(status=TaskState.COMPLETED.value).inc()
    return task
