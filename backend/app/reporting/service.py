"""Evidence-based review report generator."""

from sqlalchemy.orm import Session

from app.db import Attempt, Patch, QualityResult, Report, Task, TestRun


def generate_review_report(db: Session, task: Task) -> Report:
    """Build and persist an evidence-based Markdown + JSON review report."""
    latest_patch = (
        db.query(Patch)
        .filter(Patch.task_id == task.id)
        .order_by(Patch.created_at.desc())
        .first()
    )
    attempts = (
        db.query(Attempt)
        .filter(Attempt.task_id == task.id)
        .order_by(Attempt.attempt_number.asc())
        .all()
    )
    quality_results = (
        db.query(QualityResult)
        .filter(QualityResult.task_id == task.id)
        .order_by(QualityResult.created_at.asc())
        .all()
    )
    test_runs = (
        db.query(TestRun)
        .filter(TestRun.task_id == task.id)
        .order_by(TestRun.created_at.asc())
        .all()
    )

    critical_gates = {"patch_validation", "syntax", "tests", "security"}
    failed_critical = [
        q for q in quality_results if q.gate_name in critical_gates and q.status in ("FAIL", "ERROR", "TIMEOUT")
    ]
    recommendation = "APPROVE_READY" if not failed_critical and latest_patch and latest_patch.applied else "REVIEW_REQUIRED"

    lines = [
        f"# CodePilot Review Report: {task.title}",
        "",
        f"- **Task ID**: `{task.id}`",
        f"- **Status**: `{task.status}`",
        f"- **Recommendation**: `{recommendation}`",
        f"- **Attempts**: {len(attempts)} (repairs used: {task.repair_attempts_used}/{task.max_repair_attempts})",
        f"- **Tokens / Cost**: {task.tokens_used} tokens / ${task.cost_usd:.4f}",
        "",
        "## Patch Summary",
    ]
    if latest_patch:
        lines.extend([
            f"- **Patch Hash**: `{latest_patch.patch_hash[:12]}`",
            f"- **Files Changed**: {', '.join(latest_patch.files_changed_json) or 'none'}",
            f"- **Diff Size**: +{latest_patch.lines_added} / -{latest_patch.lines_removed}",
        ])
    else:
        lines.append("- No patch generated.")

    lines.extend(["", "## Quality Gates"])
    for q in quality_results:
        lines.append(f"- **{q.gate_name}**: `{q.status}` — {q.summary}")

    if test_runs:
        lines.extend(["", "## Test Runs"])
        for tr in test_runs:
            lines.append(f"- `{tr.command}` -> `{tr.status}` (exit={tr.exit_code}, {tr.duration_ms}ms)")

    markdown_body = "\n".join(lines)
    evidence = {
        "patch_hash": latest_patch.patch_hash if latest_patch else None,
        "files_changed": latest_patch.files_changed_json if latest_patch else [],
        "quality_gates": [{"gate": q.gate_name, "status": q.status, "summary": q.summary} for q in quality_results],
        "attempts": len(attempts),
        "tokens_used": task.tokens_used,
        "cost_usd": task.cost_usd,
    }

    report = Report(
        task_id=task.id,
        summary=f"{recommendation}: {len(quality_results)} quality gate(s) recorded",
        markdown_body=markdown_body,
        recommendation=recommendation,
        evidence_json=evidence,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report
