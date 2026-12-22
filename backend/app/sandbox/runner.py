"""Isolated sandbox execution manager (Docker container + restricted local fallback)."""

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from app.core.config import get_settings
from app.core.exceptions import SecurityViolationError
from app.core.logging import redact_secrets

ALLOWED_SANDBOX_BINARIES = frozenset({"pytest", "ruff", "mypy", "python", "python3"})


@dataclass
class SandboxResult:
    """Structured result of running a command in an isolated sandbox."""

    command: str
    status: str  # PASS, FAIL, NOT_FOUND, SKIPPED, ERROR, TIMEOUT
    exit_code: int | None
    duration_ms: int
    stdout: str
    stderr: str


def _validate_command(argv: list[str]) -> None:
    if not argv:
        raise SecurityViolationError("Empty sandbox command rejected")
    exe = Path(argv[0]).name.lower()
    if exe.endswith(".exe"):
        exe = exe[:-4]
    if exe not in ALLOWED_SANDBOX_BINARIES:
        raise SecurityViolationError(f"Command {argv[0]!r} is not in sandbox allowlist")


class DockerSandboxRunner:
    """Runs allowlisted commands inside hardened, network-disabled Docker containers."""

    def build_docker_cmd(self, worktree_root: Path, argv: list[str], container_name: str) -> list[str]:
        settings = get_settings()
        _validate_command(argv)
        cmd = [
            "docker",
            "run",
            "--rm",
            "--name",
            container_name,
            "--user",
            "10002:10002",
            "--cpus",
            str(settings.sandbox_cpu_limit),
            "--memory",
            settings.sandbox_memory_limit,
            "--pids-limit",
            str(settings.sandbox_pids_limit),
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "-v",
            f"{worktree_root.resolve()}:/workspace:rw",
            "--workdir",
            "/workspace",
        ]
        if settings.sandbox_network_disabled:
            cmd.extend(["--network", "none"])
        cmd.append(settings.sandbox_image)
        cmd.extend(argv)
        return cmd

    def run(self, worktree_root: Path, argv: list[str], timeout_seconds: int | None = None) -> SandboxResult:
        settings = get_settings()
        timeout = timeout_seconds or settings.sandbox_timeout_seconds
        container_name = f"codepilot-sbx-{uuid4().hex[:12]}"
        docker_cmd = self.build_docker_cmd(worktree_root, argv, container_name)
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                docker_cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
            )
            dur = int((time.perf_counter() - t0) * 1000)
            cap = settings.sandbox_max_output_bytes
            return SandboxResult(
                command=" ".join(argv),
                status="PASS" if proc.returncode == 0 else "FAIL",
                exit_code=proc.returncode,
                duration_ms=dur,
                stdout=redact_secrets(proc.stdout[:cap]),
                stderr=redact_secrets(proc.stderr[:cap]),
            )
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "rm", "-f", container_name], capture_output=True, shell=False)
            dur = int((time.perf_counter() - t0) * 1000)
            return SandboxResult(" ".join(argv), "TIMEOUT", None, dur, "", "Sandbox timed out")
        except OSError as exc:
            dur = int((time.perf_counter() - t0) * 1000)
            return SandboxResult(" ".join(argv), "ERROR", None, dur, "", redact_secrets(str(exc)))


class LocalRestrictedSandboxRunner:
    """Fallback restricted runner for environments without Docker daemon access."""

    def run(self, worktree_root: Path, argv: list[str], timeout_seconds: int | None = None) -> SandboxResult:
        settings = get_settings()
        _validate_command(argv)
        timeout = timeout_seconds or settings.sandbox_timeout_seconds
        exe = argv[0]
        if exe in ("python", "python3"):
            resolved_argv = [sys.executable, *argv[1:]]
        else:
            found = shutil.which(exe)
            if not found:
                # Try python -m <tool> in current venv
                resolved_argv = [sys.executable, "-m", exe, *argv[1:]]
            else:
                resolved_argv = [found, *argv[1:]]

        allow_keys = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT", "HOME", "USERPROFILE")
        env = {k: os.environ[k] for k in allow_keys if k in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = str(worktree_root)

        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                resolved_argv,
                cwd=str(worktree_root),
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                shell=False,
            )
            dur = int((time.perf_counter() - t0) * 1000)
            cap = settings.sandbox_max_output_bytes
            if proc.returncode != 0 and f"No module named {exe}" in proc.stderr:
                return SandboxResult(" ".join(argv), "NOT_FOUND", proc.returncode, dur, "", proc.stderr[:cap])
            return SandboxResult(
                command=" ".join(argv),
                status="PASS" if proc.returncode == 0 else "FAIL",
                exit_code=proc.returncode,
                duration_ms=dur,
                stdout=redact_secrets(proc.stdout[:cap]),
                stderr=redact_secrets(proc.stderr[:cap]),
            )
        except subprocess.TimeoutExpired:
            dur = int((time.perf_counter() - t0) * 1000)
            return SandboxResult(" ".join(argv), "TIMEOUT", None, dur, "", "Execution timed out")
        except OSError as exc:
            dur = int((time.perf_counter() - t0) * 1000)
            return SandboxResult(" ".join(argv), "ERROR", None, dur, "", redact_secrets(str(exc)))


def get_sandbox_runner() -> DockerSandboxRunner | LocalRestrictedSandboxRunner:
    """Return configured sandbox runner."""
    settings = get_settings()
    if settings.sandbox_backend == "docker":
        return DockerSandboxRunner()
    return LocalRestrictedSandboxRunner()
