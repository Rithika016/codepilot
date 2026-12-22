"""Phase 5 & 6 tests: patch validation/apply/rollback, Docker sandbox flags, quality gates."""

import subprocess
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationError
from app.db import Repository, Task, User
from app.patching.engine import apply_patch, rollback_patch, validate_patch
from app.quality.engine import run_quality_gates
from app.sandbox.runner import DockerSandboxRunner


def _make_git_worktree(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=path, check=True)
    (path / "calc.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    (path / "test_calc.py").write_text(
        "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, capture_output=True)


def test_patch_validation_rejects_traversal_and_secrets(tmp_path: Path) -> None:
    _make_git_worktree(tmp_path)
    bad_diff = "--- a/../evil.py\n+++ b/../evil.py\n@@ -1 +1 @@\n-a\n+b\n"
    rep = validate_patch(bad_diff, tmp_path)
    assert not rep.valid
    assert any("Unsafe patch path" in e for e in rep.errors)

    secret_diff = "--- a/.env\n+++ b/.env\n@@ -1 +1 @@\n-A=1\n+A=2\n"
    rep2 = validate_patch(secret_diff, tmp_path)
    assert not rep2.valid
    assert any("Forbidden patch target" in e for e in rep2.errors)


def test_patch_apply_rollback_and_quality_gates(
    db_session: Session,
    test_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("SANDBOX_BACKEND", "local_restricted")
    get_settings.cache_clear()
    wt = tmp_path / "wt"
    _make_git_worktree(wt)
    valid_diff = (
        "--- a/calc.py\n"
        "+++ b/calc.py\n"
        "@@ -1,2 +1,3 @@\n"
        " def add(a: int, b: int) -> int:\n"
        "+    # validated\n"
        "     return a + b\n"
    )
    rep = validate_patch(valid_diff, wt)
    assert rep.valid
    changed = apply_patch(valid_diff, wt)
    assert changed == ["calc.py"]
    assert "# validated" in (wt / "calc.py").read_text(encoding="utf-8")

    repo = Repository(owner_id=test_user.id, name="calc", source_url_or_path=str(wt))
    db_session.add(repo)
    db_session.flush()
    task = Task(repository_id=repo.id, created_by_id=test_user.id, title="Update calc", description="Test")
    db_session.add(task)
    db_session.commit()

    gates = run_quality_gates(db_session, task.id, None, wt, rep)
    by_name = {g.gate_name: g.status for g in gates}
    assert by_name["patch_validation"] == "PASS"
    assert by_name["syntax"] == "PASS"
    assert by_name["tests"] == "PASS"
    assert by_name["security"] == "PASS"

    rollback_patch(wt)
    assert "# validated" not in (wt / "calc.py").read_text(encoding="utf-8")


def test_patch_syntax_error_triggers_automatic_rollback(tmp_path: Path) -> None:
    _make_git_worktree(tmp_path)
    broken_diff = (
        "--- a/calc.py\n"
        "+++ b/calc.py\n"
        "@@ -1,2 +1,3 @@\n"
        " def add(a: int, b: int) -> int:\n"
        "+    def broken(:\n"
        "     return a + b\n"
    )
    with pytest.raises(ValidationError):
        apply_patch(broken_diff, tmp_path)
    assert "broken(" not in (tmp_path / "calc.py").read_text(encoding="utf-8")


def test_docker_sandbox_command_enforces_isolation_flags(tmp_path: Path) -> None:
    runner = DockerSandboxRunner()
    cmd = runner.build_docker_cmd(tmp_path, ["pytest", "-q"], "sbx-1")
    assert "--network" in cmd and "none" in cmd
    assert "--read-only" in cmd
    assert "--user" in cmd
    assert "--pids-limit" in cmd
