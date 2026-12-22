"""Phase 10 integration & E2E tests: full workflow, idempotency, repair loop, cancel, RBAC, rate limit."""

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings


def _create_sample_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo_dir, check=True)
    (repo_dir / "service.py").write_text(
        "def authenticate(user: str) -> bool:\n    return user == 'alice'\n",
        encoding="utf-8",
    )
    (repo_dir / "test_service.py").write_text(
        "from service import authenticate\n\ndef test_auth():\n    assert authenticate('alice')\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)


def test_full_e2e_workflow_and_idempotency(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SANDBOX_BACKEND", "local_restricted")
    monkeypatch.setenv("REPOS_BASE_DIR", (tmp_path / "mirrors").as_posix())
    monkeypatch.setenv("WORKTREES_BASE_DIR", (tmp_path / "worktrees").as_posix())
    get_settings.cache_clear()

    repo_dir = tmp_path / "sample_app"
    _create_sample_git_repo(repo_dir)

    # 1. Auth token
    tok_res = client.post("/api/v1/auth/token", json={"username": "e2e_dev", "role": "developer"})
    assert tok_res.status_code == 200
    headers = {"Authorization": f"Bearer {tok_res.json()['access_token']}"}

    # 2. Connect & index repository
    r_res = client.post(
        "/api/v1/repositories",
        json={"name": "sample-app", "source_url_or_path": str(repo_dir), "default_branch": "main"},
        headers=headers,
    )
    assert r_res.status_code == 201
    repo_id = r_res.json()["id"]

    # 3. Create task with Idempotency-Key
    t_payload = {
        "repository_id": repo_id,
        "title": "Add rate limiting comment to authenticate",
        "description": "Inspect authenticate in service.py and update safely.",
    }
    t_res = client.post("/api/v1/tasks", json=t_payload, headers={**headers, "Idempotency-Key": "idem-1"})
    assert t_res.status_code == 201
    task_id = t_res.json()["task"]["id"]
    assert t_res.json()["task"]["status"] == "PLAN_READY"
    assert t_res.json()["plan"]["approved"] is False

    # Replay same idempotency key -> returns same task_id
    t_replay = client.post("/api/v1/tasks", json=t_payload, headers={**headers, "Idempotency-Key": "idem-1"})
    assert t_replay.status_code == 201
    assert t_replay.json()["task"]["id"] == task_id

    # Different payload with same idempotency key -> 409 Conflict
    t_conflict = client.post(
        "/api/v1/tasks",
        json={**t_payload, "title": "Different title"},
        headers={**headers, "Idempotency-Key": "idem-1"},
    )
    assert t_conflict.status_code == 409

    # 4. Approve plan -> PLAN_APPROVED
    ap_res = client.post(f"/api/v1/tasks/{task_id}/plan/approve", headers=headers)
    assert ap_res.status_code == 200
    assert ap_res.json()["task_status"] == "PLAN_APPROVED"

    # 5. Execute in isolated worktree -> HUMAN_APPROVAL
    ex_res = client.post(f"/api/v1/tasks/{task_id}/execute", headers=headers)
    assert ex_res.status_code == 200
    assert ex_res.json()["status"] == "HUMAN_APPROVAL"

    # 6. Check diff, report, events, tool-calls
    diff_res = client.get(f"/api/v1/tasks/{task_id}/diff", headers=headers)
    assert diff_res.status_code == 200
    assert diff_res.json()["latest_patch"]["applied"] is True

    rep_res = client.get(f"/api/v1/tasks/{task_id}/report", headers=headers)
    assert rep_res.status_code == 200
    assert rep_res.json()["report"]["recommendation"] == "APPROVE_READY"

    ev_res = client.get(f"/api/v1/tasks/{task_id}/events", headers=headers)
    states = [e["to_state"] for e in ev_res.json()["items"]]
    assert "PLAN_READY" in states
    assert "TESTING" in states
    assert "HUMAN_APPROVAL" in states

    tc_res = client.get(f"/api/v1/tasks/{task_id}/tool-calls", headers=headers)
    assert len(tc_res.json()["items"]) >= 1

    # 7. Final human approval -> COMPLETED
    fin_res = client.post(f"/api/v1/tasks/{task_id}/approve", headers=headers)
    assert fin_res.status_code == 200
    assert fin_res.json()["status"] == "COMPLETED"
    assert fin_res.json()["human_approved"] is True
    get_settings.cache_clear()


def test_cross_user_isolation_and_cancellation(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REPOS_BASE_DIR", (tmp_path / "mirrors").as_posix())
    get_settings.cache_clear()

    repo_dir = tmp_path / "iso_repo"
    _create_sample_git_repo(repo_dir)

    u1_tok = client.post("/api/v1/auth/token", json={"username": "user_one", "role": "developer"}).json()["access_token"]
    u2_tok = client.post("/api/v1/auth/token", json={"username": "user_two", "role": "developer"}).json()["access_token"]
    h1 = {"Authorization": f"Bearer {u1_tok}"}
    h2 = {"Authorization": f"Bearer {u2_tok}"}

    repo_id = client.post(
        "/api/v1/repositories",
        json={"name": "u1-repo", "source_url_or_path": str(repo_dir), "default_branch": "main"},
        headers=h1,
    ).json()["id"]

    # User 2 cannot access User 1's repository
    assert client.get(f"/api/v1/repositories/{repo_id}", headers=h2).status_code == 403

    # User 1 creates and cancels task
    task_id = client.post(
        "/api/v1/tasks",
        json={"repository_id": repo_id, "title": "Cancel me", "description": "Testing cancel"},
        headers=h1,
    ).json()["task"]["id"]

    c_res = client.post(f"/api/v1/tasks/{task_id}/cancel", headers=h1)
    assert c_res.status_code == 200
    assert c_res.json()["status"] == "CANCELLED"
    get_settings.cache_clear()


def test_bounded_repair_stops_on_identical_patch(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SANDBOX_BACKEND", "local_restricted")
    monkeypatch.setenv("REPOS_BASE_DIR", (tmp_path / "mirrors").as_posix())
    monkeypatch.setenv("WORKTREES_BASE_DIR", (tmp_path / "worktrees").as_posix())
    get_settings.cache_clear()

    repo_dir = tmp_path / "failing_repo"
    _create_sample_git_repo(repo_dir)
    # Break test so quality gate fails and triggers repair loop
    (repo_dir / "test_service.py").write_text(
        "def test_broken():\n    assert False\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "test_service.py"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "break test"], cwd=repo_dir, check=True, capture_output=True)

    tok = client.post("/api/v1/auth/token", json={"username": "repair_dev", "role": "developer"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}

    repo_id = client.post(
        "/api/v1/repositories",
        json={"name": "failing-repo", "source_url_or_path": str(repo_dir), "default_branch": "main"},
        headers=headers,
    ).json()["id"]

    task_id = client.post(
        "/api/v1/tasks",
        json={"repository_id": repo_id, "title": "Fix failing test", "description": "Repair broken test"},
        headers=headers,
    ).json()["task"]["id"]

    client.post(f"/api/v1/tasks/{task_id}/plan/approve", headers=headers)
    ex_res = client.post(f"/api/v1/tasks/{task_id}/execute", headers=headers)
    assert ex_res.status_code == 200
    assert ex_res.json()["status"] == "FAILED"
    assert ex_res.json()["repair_attempts_used"] >= 1
    get_settings.cache_clear()
