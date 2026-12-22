"""Reproducible CodePilot benchmark runner over real Git repositories."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db import Base, Plan, QualityResult, Repository, Task, User  # noqa: E402
from app.indexing.indexer import index_repository  # noqa: E402
from app.orchestrator.pipeline import approve_final_task, execute_approved_task  # noqa: E402
from app.orchestrator.state_machine import TaskState, transition_task  # noqa: E402
from app.planner.service import approve_task_plan, create_task_plan  # noqa: E402


def run_benchmarks() -> dict[str, object]:
    dataset_path = Path(__file__).parent / "dataset.json"
    cases = json.loads(dataset_path.read_text(encoding="utf-8"))

    results: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        os.environ["APP_ENV"] = "test"
        os.environ["LLM_PROVIDER"] = os.environ.get("LLM_PROVIDER", "mock")
        os.environ["SANDBOX_BACKEND"] = "local_restricted"
        os.environ["REPOS_BASE_DIR"] = (tmp_path / "mirrors").as_posix()
        os.environ["WORKTREES_BASE_DIR"] = (tmp_path / "worktrees").as_posix()
        get_settings.cache_clear()

        db_url = f"sqlite:///{(tmp_path / 'bench.db').as_posix()}"
        engine = create_engine(db_url, connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=engine)
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        db = SessionLocal()

        user = User(username="bench", email="bench@codepilot.local", role="developer")
        db.add(user)
        db.commit()
        db.refresh(user)

        for case in cases:
            repo_dir = tmp_path / case["id"]
            repo_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "bench@example.com"], cwd=repo_dir, check=True)
            subprocess.run(["git", "config", "user.name", "Bench"], cwd=repo_dir, check=True)
            for fname, content in case["files"].items():
                (repo_dir / fname).write_text(content, encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)

            t0 = time.perf_counter()
            repo = Repository(owner_id=user.id, name=case["id"], source_url_or_path=str(repo_dir))
            db.add(repo)
            db.commit()

            task = Task(
                repository_id=repo.id,
                created_by_id=user.id,
                title=case["title"],
                description=case["description"],
            )
            db.add(task)
            db.commit()

            transition_task(db, task, TaskState.VALIDATED, "Validated")
            snap = index_repository(db, repo)
            task.snapshot_id = snap.id
            db.commit()
            transition_task(db, task, TaskState.INDEXED, "Indexed")

            plan: Plan = create_task_plan(db, task, repo, snap)
            approve_task_plan(db, task, user.id)
            execute_approved_task(db, task, repo, snap)
            if task.status == TaskState.HUMAN_APPROVAL.value:
                approve_final_task(db, task, user.id)

            latency_ms = int((time.perf_counter() - t0) * 1000)
            q_tests = (
                db.query(QualityResult)
                .filter(QualityResult.task_id == task.id, QualityResult.gate_name == "tests")
                .order_by(QualityResult.created_at.desc())
                .first()
            )
            localized = case["expected_file"] in plan.target_files_json
            results.append({
                "id": case["id"],
                "category": case["category"],
                "status": task.status,
                "localized_correct_file": localized,
                "tests_status": q_tests.status if q_tests else "NOT_RUN",
                "repair_attempts": task.repair_attempts_used,
                "tokens_used": task.tokens_used,
                "cost_usd": task.cost_usd,
                "latency_ms": latency_ms,
                "human_approved": task.human_approved,
            })

        db.close()
        engine.dispose()

    total = len(results)
    succeeded = sum(1 for r in results if r["status"] == "COMPLETED")
    localized_hits = sum(1 for r in results if r["localized_correct_file"])
    tests_passed = sum(1 for r in results if r["tests_status"] == "PASS")
    summary = {
        "provider": os.environ.get("LLM_PROVIDER", "mock"),
        "total_cases": total,
        "task_success_rate": round(succeeded / total, 4) if total else 0.0,
        "file_localization_rate": round(localized_hits / total, 4) if total else 0.0,
        "tests_pass_rate": round(tests_passed / total, 4) if total else 0.0,
        "avg_latency_ms": round(sum(int(r["latency_ms"]) for r in results) / total, 1) if total else 0.0,
        "total_tokens": sum(int(r["tokens_used"]) for r in results),
        "total_cost_usd": round(sum(float(r["cost_usd"]) for r in results), 6),
        "cases": results,
    }
    return summary


if __name__ == "__main__":
    report = run_benchmarks()
    out_path = Path(__file__).parent / "latest_results.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
