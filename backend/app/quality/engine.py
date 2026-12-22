"""Quality gates engine: syntax, tests, lint, typing, static security, diff limits."""

import ast
import re
from pathlib import Path

from sqlalchemy.orm import Session

from app.db import QualityResult, TestRun
from app.patching.engine import PatchValidationReport
from app.sandbox.runner import SandboxResult, get_sandbox_runner

_SECURITY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("unsafe_eval_exec", re.compile(r"\b(eval|exec)\s*\(")),
    ("subprocess_shell_true", re.compile(r"shell\s*=\s*True")),
    ("hardcoded_secret", re.compile(r"(?i)(password|api_key|secret_key)\s*=\s*['\"][^'\"]{8,}['\"]")),
]


def _run_static_security_scan(worktree_root: Path, files: list[str]) -> tuple[str, str, list[dict[str, str]]]:
    findings: list[dict[str, str]] = []
    for rel in files:
        fpath = worktree_root / rel
        if not fpath.is_file() or not rel.endswith(".py"):
            continue
        lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        for idx, line in enumerate(lines, start=1):
            for name, pat in _SECURITY_PATTERNS:
                if pat.search(line):
                    findings.append({"file": rel, "line": str(idx), "rule": name})
    if findings:
        return "FAIL", f"{len(findings)} static security issue(s) found", findings
    return "PASS", "No static security issues found in changed Python files", []


def run_quality_gates(
    db: Session,
    task_id: str,
    attempt_id: str | None,
    worktree_root: Path,
    patch_report: PatchValidationReport,
) -> list[QualityResult]:
    """Execute quality gates and persist TestRun + QualityResult records honestly."""
    runner = get_sandbox_runner()
    results: list[QualityResult] = []

    def _record_gate(gate: str, status: str, summary: str, details: dict[str, object] | None = None) -> None:
        qr = QualityResult(
            task_id=task_id,
            attempt_id=attempt_id,
            gate_name=gate,
            status=status,
            summary=summary,
            details_json=details or {},
        )
        db.add(qr)
        results.append(qr)

    # 1. Patch validation & diff limits
    _record_gate(
        "patch_validation",
        "PASS" if patch_report.valid else "FAIL",
        "Patch validated" if patch_report.valid else "; ".join(patch_report.errors),
        {"files_changed": patch_report.files_changed, "lines_added": patch_report.lines_added},
    )

    # 2. Syntax check on changed Python files
    py_files = [f for f in patch_report.files_changed if f.endswith(".py")]
    if not py_files:
        _record_gate("syntax", "SKIPPED", "No Python files changed")
    else:
        syntax_errors: list[str] = []
        for rel in py_files:
            fpath = worktree_root / rel
            if fpath.is_file():
                try:
                    ast.parse(fpath.read_text(encoding="utf-8"), filename=rel)
                except SyntaxError as exc:
                    syntax_errors.append(f"{rel}:{exc.lineno}: {exc.msg}")
        _record_gate(
            "syntax",
            "FAIL" if syntax_errors else "PASS",
            "; ".join(syntax_errors) if syntax_errors else f"Checked {len(py_files)} Python file(s)",
        )

    # 3. Unit/integration tests via pytest
    has_tests = any(
        p.name.startswith("test_") or p.name.endswith("_test.py")
        for p in worktree_root.rglob("*.py")
        if ".git" not in p.parts
    )
    if not has_tests:
        _record_gate("tests", "NOT_FOUND", "No test files found in repository")
    else:
        res: SandboxResult = runner.run(worktree_root, ["pytest", "-q"])
        db.add(
            TestRun(
                task_id=task_id,
                attempt_id=attempt_id,
                runner_type="pytest",
                command=res.command,
                status=res.status,
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                stdout=res.stdout,
                stderr=res.stderr,
            )
        )
        _record_gate(
            "tests",
            res.status,
            f"pytest exited with {res.exit_code} ({res.duration_ms} ms)",
            {"stdout": res.stdout[:1000], "stderr": res.stderr[:1000]},
        )

    # 4. Lint (Ruff) & Typing (mypy)
    for gate_name, argv in (("lint", ["ruff", "check", "."]), ("typing", ["mypy", "."])):
        check_res = runner.run(worktree_root, argv)
        _record_gate(
            gate_name,
            check_res.status,
            f"{argv[0]}: {check_res.status}",
            {"stdout": check_res.stdout[:800], "stderr": check_res.stderr[:800]},
        )

    # 5. Static security scan on changed files
    sec_status, sec_summary, sec_findings = _run_static_security_scan(
        worktree_root, patch_report.files_changed
    )
    _record_gate("security", sec_status, sec_summary, {"findings": sec_findings})

    db.commit()
    return results
