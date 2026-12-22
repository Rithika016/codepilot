"""Phase 2 verification tests: config, DB models, Alembic migration, health, metrics."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.core.logging import redact_secrets
from app.db import Repository, User


def test_health_and_metrics_endpoints(client: TestClient) -> None:
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    ready = client.get("/api/v1/health/ready")
    assert ready.status_code == 200
    assert ready.json()["database"] == "connected"

    metrics = client.get("/api/v1/metrics")
    assert metrics.status_code == 200
    assert "python_gc_" in metrics.text or "process_" in metrics.text


def test_alembic_upgrade_creates_all_tables(tmp_path: Path, monkeypatch: object) -> None:
    db_path = tmp_path / "alembic_test.db"
    backend_dir = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")  # type: ignore[attr-defined]
    from app.core.config import get_settings

    get_settings.cache_clear()
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    command.upgrade(cfg, "head")

    from sqlalchemy import create_engine

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    expected = {
        "users",
        "repositories",
        "snapshots",
        "index_records",
        "tasks",
        "plans",
        "attempts",
        "tool_calls",
        "patches",
        "test_runs",
        "quality_results",
        "reports",
        "task_events",
        "audit_events",
        "idempotency_records",
    }
    assert expected.issubset(tables)
    engine.dispose()
    get_settings.cache_clear()


def test_orm_user_and_repository_roundtrip(db_session: Session, test_user: User) -> None:
    repo = Repository(
        owner_id=test_user.id,
        name="sample-repo",
        source_url_or_path="/tmp/sample-repo",
        default_branch="main",
    )
    db_session.add(repo)
    db_session.commit()
    db_session.refresh(repo)
    assert repo.id is not None
    assert repo.status == "CONNECTED"


def test_secret_redaction_filters_tokens() -> None:
    raw = "api_key=super_secret_value_12345 Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc.def"
    cleaned = redact_secrets(raw)
    assert "super_secret_value_12345" not in cleaned
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
