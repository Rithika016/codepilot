"""Unified diff parser, validator, isolated applier, and rollback engine."""

import ast
import hashlib
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from app.core.config import get_settings
from app.core.exceptions import SecurityViolationError, ValidationError
from app.ingestion.git_safe import _run_git, is_secret_file

_DIFF_FILE_RE = re.compile(r"^\+\+\+\s+(?:b/)?(.+)$")
_HUNK_HEADER_RE = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")


@dataclass
class PatchValidationReport:
    """Result of validating a unified diff before applying."""

    valid: bool
    patch_hash: str
    files_changed: list[str] = field(default_factory=list)
    lines_added: int = 0
    lines_removed: int = 0
    errors: list[str] = field(default_factory=list)


def compute_patch_hash(unified_diff: str) -> str:
    """Deterministic SHA-256 hash of normalized diff text."""
    return hashlib.sha256(unified_diff.strip().encode("utf-8")).hexdigest()


def parse_diff_stats(unified_diff: str) -> tuple[list[str], int, int]:
    """Extract changed file paths and added/removed line counts from a unified diff."""
    files: list[str] = []
    added = 0
    removed = 0
    for line in unified_diff.splitlines():
        if m := _DIFF_FILE_RE.match(line):
            fpath = m.group(1).strip()
            if fpath != "/dev/null" and fpath not in files:
                files.append(fpath)
        elif line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return files, added, removed


def _validate_rel_path(rel_path: str, worktree_root: Path) -> Path:
    if not rel_path or rel_path.startswith(("/", "\\")) or ".." in Path(rel_path).parts:
        raise SecurityViolationError(f"Unsafe patch path rejected: {rel_path!r}")
    if rel_path.startswith(".git/") or "/.git/" in rel_path or is_secret_file(rel_path):
        raise SecurityViolationError(f"Forbidden patch target rejected: {rel_path!r}")
    root_resolved = worktree_root.resolve()
    target = (root_resolved / rel_path).resolve()
    if not str(target).startswith(str(root_resolved)):
        raise SecurityViolationError(f"Patch path escapes worktree: {rel_path!r}")
    if target.is_symlink():
        raise SecurityViolationError(f"Patch target cannot be a symlink: {rel_path!r}")
    return target


def validate_patch(
    unified_diff: str,
    worktree_root: Path,
    *,
    allowed_files: set[str] | None = None,
    max_lines: int | None = None,
    max_files: int | None = None,
) -> PatchValidationReport:
    """Validate diff structure, paths, scope, limits, and git-apply cleanliness."""
    settings = get_settings()
    max_l = max_lines or settings.max_diff_lines
    max_f = max_files or settings.max_diff_files
    patch_hash = compute_patch_hash(unified_diff)

    if not unified_diff.strip():
        return PatchValidationReport(False, patch_hash, errors=["Empty unified diff"])

    files, added, removed = parse_diff_stats(unified_diff)
    errors: list[str] = []

    if not files:
        errors.append("No target files found in unified diff")
    if len(files) > max_f:
        errors.append(f"Diff modifies {len(files)} files, exceeding limit {max_f}")
    if added + removed > max_l:
        errors.append(f"Diff changes {added + removed} lines, exceeding limit {max_l}")

    for fpath in files:
        try:
            _validate_rel_path(fpath, worktree_root)
        except SecurityViolationError as exc:
            errors.append(exc.message)
        if allowed_files is not None and fpath not in allowed_files:
            errors.append(f"File {fpath!r} is outside approved plan scope")

    if not errors:
        proc = subprocess.run(
            ["git", "apply", "--check", "-"],
            input=unified_diff,
            cwd=str(worktree_root),
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
        )
        if proc.returncode != 0:
            errors.append(f"git apply --check failed: {proc.stderr.strip()}")

    return PatchValidationReport(
        valid=len(errors) == 0,
        patch_hash=patch_hash,
        files_changed=files,
        lines_added=added,
        lines_removed=removed,
        errors=errors,
    )


def apply_patch(unified_diff: str, worktree_root: Path) -> list[str]:
    """Apply a validated unified diff to worktree_root and verify Python syntax."""
    report = validate_patch(unified_diff, worktree_root)
    if not report.valid:
        raise ValidationError("Patch validation failed", details={"errors": report.errors})

    proc = subprocess.run(
        ["git", "apply", "-"],
        input=unified_diff,
        cwd=str(worktree_root),
        capture_output=True,
        text=True,
        timeout=15,
        shell=False,
    )
    if proc.returncode != 0:
        raise ValidationError(f"Failed to apply patch: {proc.stderr.strip()}")

    # Verify Python syntax on modified .py files; rollback immediately on syntax error
    for rel in report.files_changed:
        if rel.endswith(".py"):
            fpath = worktree_root / rel
            if fpath.is_file():
                try:
                    ast.parse(fpath.read_text(encoding="utf-8"), filename=rel)
                except SyntaxError as exc:
                    rollback_patch(worktree_root)
                    raise ValidationError(
                        f"Post-patch Python syntax error in {rel}:{exc.lineno}: {exc.msg}"
                    ) from exc
    return report.files_changed


def rollback_patch(worktree_root: Path) -> None:
    """Restore worktree to clean HEAD state."""
    _run_git(["checkout", "--", "."], cwd=worktree_root)
    _run_git(["clean", "-fd"], cwd=worktree_root)
