"""Shared pytest fixtures for CodePilot tests."""

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db import Base, User, get_db
from app.main import create_app


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    """Isolated settings per test using temporary SQLite DB and workspace dirs."""
    db_file = tmp_path / "test_codepilot.db"
    return Settings(
        app_env="test",
        database_url=f"sqlite:///{db_file.as_posix()}",
        auth_enabled=True,
        jwt_secret="test-jwt-secret-32-chars-minimum-ok",
        llm_provider="mock",
        sandbox_backend="local_restricted",
        repos_base_dir=(tmp_path / "repos").as_posix(),
        worktrees_base_dir=(tmp_path / "worktrees").as_posix(),
        artifacts_base_dir=(tmp_path / "artifacts").as_posix(),
    )


@pytest.fixture()
def db_session(test_settings: Settings) -> Generator[Session, None, None]:
    """Create a fresh SQLite schema and session for each test."""
    engine = create_engine(
        test_settings.database_url,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def test_user(db_session: Session) -> User:
    """Default developer user in test DB."""
    user = User(
        username="alice",
        email="alice@example.com",
        role="developer",
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture()
def client(db_session: Session, test_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    """FastAPI TestClient wired to the isolated test DB and settings."""
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()
    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as tc:
        yield tc
    get_settings.cache_clear()
