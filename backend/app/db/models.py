"""Normalized SQLAlchemy 2.x ORM models for CodePilot."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utc_now


class User(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Authenticated platform user with role-based permissions."""

    __tablename__ = "users"

    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="developer", nullable=False)
    api_key_hash: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Repository(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Connected Git repository."""

    __tablename__ = "repositories"

    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_url_or_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    default_branch: Mapped[str] = mapped_column(String(128), default="main", nullable=False)
    local_mirror_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    last_indexed_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    languages_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    build_systems_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="CONNECTED", nullable=False)

    snapshots: Mapped[list["Snapshot"]] = relationship(back_populates="repository", cascade="all, delete-orphan")
    tasks: Mapped[list["Task"]] = relationship(back_populates="repository", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("owner_id", "name", name="uq_repo_owner_name"),
    )


class Snapshot(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Commit-versioned repository snapshot."""

    __tablename__ = "snapshots"

    repository_id: Mapped[str] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch: Mapped[str] = mapped_column(String(128), nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    file_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    symbol_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    test_file_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    index_status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)

    repository: Mapped["Repository"] = relationship(back_populates="snapshots")
    index_records: Mapped[list["IndexRecord"]] = relationship(
        back_populates="snapshot", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("repository_id", "commit_sha", name="uq_snapshot_repo_commit"),
    )


class IndexRecord(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Per-file structural index record scoped to a commit snapshot."""

    __tablename__ = "index_records"

    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("snapshots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    language: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    symbols_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    imports_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    interfaces_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    summary_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    embedding_json: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)

    snapshot: Mapped["Snapshot"] = relationship(back_populates="index_records")

    __table_args__ = (
        UniqueConstraint("snapshot_id", "file_path", name="uq_index_snapshot_file"),
        Index("ix_index_file_path", "file_path"),
    )


class Task(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Engineering task submitted against a repository."""

    __tablename__ = "tasks"

    repository_id: Mapped[str] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("snapshots.id", ondelete="SET NULL"), nullable=True
    )
    created_by_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    target_branch: Mapped[str] = mapped_column(String(128), default="main", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="CREATED", nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)

    # Budgets & tracking
    max_repair_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    repair_attempts_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_tokens_budget: Mapped[int] = mapped_column(Integer, default=120_000, nullable=False)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_cost_usd: Mapped[float] = mapped_column(Float, default=2.0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=600, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    human_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    repository: Mapped["Repository"] = relationship(back_populates="tasks")
    plans: Mapped[list["Plan"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    attempts: Mapped[list["Attempt"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    patches: Mapped[list["Patch"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    reports: Mapped[list["Report"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    events: Mapped[list["TaskEvent"]] = relationship(back_populates="task", cascade="all, delete-orphan")


class Plan(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Structured engineering plan requiring human approval."""

    __tablename__ = "plans"

    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    steps_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    target_files_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    risks_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    citations_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    task: Mapped["Task"] = relationship(back_populates="plans")


class Attempt(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Individual execution or repair attempt for a task."""

    __tablename__ = "attempts"

    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="initial", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="RUNNING", nullable=False)
    model_name: Mapped[str] = mapped_column(String(100), default="mock", nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)
    tokens_input: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_output: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    diagnosis: Mapped[str | None] = mapped_column(Text, nullable=True)

    task: Mapped["Task"] = relationship(back_populates="attempts")
    tool_calls: Mapped[list["ToolCall"]] = relationship(back_populates="attempt", cascade="all, delete-orphan")


class ToolCall(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Typed tool invocation record with policy & latency tracking."""

    __tablename__ = "tool_calls"

    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("attempts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    tool_name: Mapped[str] = mapped_column(String(100), nullable=False)
    arguments_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    result_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="SUCCESS", nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    attempt: Mapped["Attempt | None"] = relationship(back_populates="tool_calls")


class Patch(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Generated and validated unified diff patch."""

    __tablename__ = "patches"

    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("attempts.id", ondelete="SET NULL"), nullable=True
    )
    patch_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    unified_diff: Mapped[str] = mapped_column(Text, nullable=False)
    files_changed_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    lines_added: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    lines_removed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    validation_status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)
    validation_errors_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    applied: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    rolled_back: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    task: Mapped["Task"] = relationship(back_populates="patches")


class TestRun(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Sandboxed test or check execution run."""

    __tablename__ = "test_runs"

    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("attempts.id", ondelete="SET NULL"), nullable=True
    )
    runner_type: Mapped[str] = mapped_column(String(64), nullable=False)
    command: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stdout: Mapped[str] = mapped_column(Text, default="", nullable=False)
    stderr: Mapped[str] = mapped_column(Text, default="", nullable=False)


class QualityResult(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Individual quality gate outcome (PASS/FAIL/NOT_FOUND/SKIPPED/ERROR/TIMEOUT)."""

    __tablename__ = "quality_results"

    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("attempts.id", ondelete="SET NULL"), nullable=True
    )
    gate_name: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class Report(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Evidence-based review report for a task."""

    __tablename__ = "reports"

    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    markdown_body: Mapped[str] = mapped_column(Text, nullable=False)
    recommendation: Mapped[str] = mapped_column(String(32), default="REVIEW_REQUIRED", nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    task: Mapped["Task"] = relationship(back_populates="reports")


class TaskEvent(Base, UUIDPrimaryKeyMixin):
    """Append-only state transition & execution timeline event."""

    __tablename__ = "task_events"

    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    task: Mapped["Task"] = relationship(back_populates="events")


class AuditEvent(Base, UUIDPrimaryKeyMixin):
    """Immutable security & compliance audit event."""

    __tablename__ = "audit_events"

    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), default="SUCCESS", nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class IdempotencyRecord(Base, UUIDPrimaryKeyMixin):
    """Stores idempotent POST responses keyed by (user_id, endpoint, key)."""

    __tablename__ = "idempotency_records"

    key: Mapped[str] = mapped_column(String(128), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("key", "endpoint", name="uq_idempotency_key_endpoint"),
    )
