"""Typed, allowlisted tool contracts with path/secret enforcement and DB trace logging."""

import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.exceptions import SecurityViolationError, ValidationError
from app.core.logging import redact_secrets
from app.db import ToolCall
from app.ingestion.git_safe import is_secret_file


class ReadFileArgs(BaseModel):
    file_path: str
    start_line: int = Field(default=1, ge=1)
    end_line: int = Field(default=120, ge=1, le=500)


class ListFilesArgs(BaseModel):
    prefix: str = ""
    limit: int = Field(default=100, ge=1, le=500)


def _resolve_safe_repo_path(repo_root: Path, rel_path: str) -> Path:
    """Ensure rel_path stays inside repo_root and is not a secret file."""
    if not rel_path or rel_path.startswith(("/", "\\")) or ".." in Path(rel_path).parts:
        raise SecurityViolationError(f"Unsafe path rejected: {rel_path!r}")
    if is_secret_file(rel_path):
        raise SecurityViolationError(f"Access to secret file rejected: {rel_path!r}")
    root_resolved = repo_root.resolve()
    target = (root_resolved / rel_path).resolve()
    if not str(target).startswith(str(root_resolved)):
        raise SecurityViolationError(f"Path traversal rejected: {rel_path!r}")
    return target


class TypedToolRunner:
    """Executes validated, read-only/typed tools against a repository workspace."""

    ALLOWED_TOOLS = frozenset({"read_file_range", "list_repo_files"})

    def __init__(self, db: Session, task_id: str, attempt_id: str | None, repo_root: Path) -> None:
        self.db = db
        self.task_id = task_id
        self.attempt_id = attempt_id
        self.repo_root = repo_root

    def execute(self, tool_name: str, raw_args: dict[str, Any]) -> dict[str, Any]:
        if tool_name not in self.ALLOWED_TOOLS:
            raise SecurityViolationError(f"Tool {tool_name!r} is not in allowlist")
        t0 = time.perf_counter()
        status = "SUCCESS"
        try:
            if tool_name == "read_file_range":
                args = ReadFileArgs.model_validate(raw_args)
                target = _resolve_safe_repo_path(self.repo_root, args.file_path)
                if not target.is_file():
                    raise ValidationError(f"File not found: {args.file_path}")
                lines = target.read_text(encoding="utf-8", errors="ignore").splitlines()
                end = min(len(lines), args.end_line)
                content = redact_secrets("\n".join(lines[args.start_line - 1 : end]))
                result: dict[str, Any] = {
                    "file_path": args.file_path,
                    "start_line": args.start_line,
                    "end_line": end,
                    "content": content,
                }
                summary = f"Read {args.file_path}:{args.start_line}-{end}"
            else:
                args_list = ListFilesArgs.model_validate(raw_args)
                files: list[str] = []
                for p in sorted(self.repo_root.rglob("*")):
                    if p.is_file() and ".git" not in p.parts:
                        rel = p.relative_to(self.repo_root).as_posix()
                        if not is_secret_file(rel) and rel.startswith(args_list.prefix):
                            files.append(rel)
                            if len(files) >= args_list.limit:
                                break
                result = {"files": files, "count": len(files)}
                summary = f"Listed {len(files)} files"
            return result
        except Exception as exc:
            status = "ERROR"
            summary = redact_secrets(str(exc))
            raise
        finally:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            self.db.add(
                ToolCall(
                    task_id=self.task_id,
                    attempt_id=self.attempt_id,
                    tool_name=tool_name,
                    arguments_json=raw_args,
                    result_summary=summary,
                    status=status,
                    latency_ms=latency_ms,
                )
            )
            self.db.commit()
