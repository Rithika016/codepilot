"""Safe Git wrapper, ignore/secret filtering, and isolated worktree management."""

import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.core.exceptions import SecurityViolationError, ValidationError

_SAFE_REF_RE = re.compile(r"^[A-Za-z0-9._/\-]{1,128}$")

EXCLUDED_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    "target",
    ".next",
    "coverage",
})

BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".svg", ".pdf",
    ".zip", ".tar", ".gz", ".bz2", ".7z", ".exe", ".dll", ".so",
    ".dylib", ".pyc", ".pyo", ".woff", ".woff2", ".ttf", ".eot",
    ".mp3", ".mp4", ".wav", ".db", ".sqlite", ".sqlite3", ".bin",
})

SECRET_FILE_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa",
    "id_ed25519",
    "*credentials*.json",
    "*secret*.json",
)


@dataclass(frozen=True)
class RepoFileEntry:
    """Validated repository file metadata."""

    rel_path: str
    abs_path: Path
    size_bytes: int
    sha256: str


def validate_git_ref(ref: str) -> str:
    """Validate branch or commit ref against shell/path injection."""
    if not ref or ".." in ref or ref.startswith("-") or not _SAFE_REF_RE.match(ref):
        raise ValidationError(f"Invalid Git ref: {ref!r}")
    return ref


def _run_git(args: list[str], cwd: Path | None = None, timeout: int = 30) -> str:
    """Execute git with shell=False and a strict non-secret environment allowlist."""
    allow_keys = (
        "PATH",
        "HOME",
        "USERPROFILE",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "COMSPEC",
        "PATHEXT",
    )
    env = {k: os.environ[k] for k in allow_keys if k in os.environ}
    env["GIT_TERMINAL_PROMPT"] = "0"
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        shell=False,
    )
    if proc.returncode != 0:
        raise ValidationError(f"Git command failed ({' '.join(args)}): {proc.stderr.strip()}")
    return proc.stdout.strip()


import stat


def _force_rmtree(path: Path) -> None:
    """Remove a directory tree including read-only .git objects on Windows."""
    if not path.exists():
        return

    def _onexc(func: object, p: str, _exc: BaseException) -> None:
        os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
        func(p)  # type: ignore[operator]

    shutil.rmtree(path, onexc=_onexc)


def validate_and_resolve_repo(source_url_or_path: str, branch: str, mirror_dir: Path) -> tuple[Path, str]:
    """Validate a Git repo/branch and clone/fetch a local mirror. Returns (mirror_path, head_commit)."""
    safe_branch = validate_git_ref(branch)
    source_path = Path(source_url_or_path)
    if source_url_or_path.startswith(("http://", "https://", "ssh://", "git@")):
        is_local = False
    else:
        if not source_path.exists() or not (source_path / ".git").exists():
            raise ValidationError(f"Source path is not a valid Git repository: {source_url_or_path}")
        is_local = True

    mirror_dir.parent.mkdir(parents=True, exist_ok=True)
    if is_local:
        resolved_src = source_path.resolve()
        _force_rmtree(mirror_dir)
        shutil.copytree(resolved_src, mirror_dir, symlinks=False)
        _run_git(["checkout", safe_branch], cwd=mirror_dir)
    else:
        if not (mirror_dir / ".git").exists():
            if mirror_dir.exists():
                shutil.rmtree(mirror_dir)
            _run_git(["clone", "--branch", safe_branch, source_url_or_path, str(mirror_dir)])
        else:
            _run_git(["fetch", "--all", "--prune"], cwd=mirror_dir)
            _run_git(["checkout", safe_branch], cwd=mirror_dir)

    commit_sha = _run_git(["rev-parse", "HEAD"], cwd=mirror_dir)
    return mirror_dir, commit_sha


def create_isolated_worktree(mirror_dir: Path, commit_sha: str, worktree_dir: Path) -> Path:
    """Create a detached isolated git worktree at commit_sha."""
    validate_git_ref(commit_sha)
    if worktree_dir.exists():
        shutil.rmtree(worktree_dir, ignore_errors=True)
    worktree_dir.parent.mkdir(parents=True, exist_ok=True)
    _run_git(["worktree", "prune"], cwd=mirror_dir)
    _run_git(["worktree", "add", "--detach", str(worktree_dir), commit_sha], cwd=mirror_dir)
    return worktree_dir


def remove_worktree(mirror_dir: Path, worktree_dir: Path) -> None:
    """Cleanly remove an isolated git worktree."""
    if worktree_dir.exists():
        try:
            _run_git(["worktree", "remove", "--force", str(worktree_dir)], cwd=mirror_dir)
        except ValidationError:
            shutil.rmtree(worktree_dir, ignore_errors=True)


def _load_ignore_patterns(repo_root: Path) -> list[str]:
    patterns: list[str] = []
    for fname in (".gitignore", ".codepilotignore"):
        fpath = repo_root / fname
        if fpath.is_file():
            for line in fpath.read_text(encoding="utf-8", errors="ignore").splitlines():
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    patterns.append(stripped.rstrip("/"))
    return patterns


def is_secret_file(rel_path: str) -> bool:
    """Return True if file name matches known secret file patterns."""
    name = Path(rel_path).name
    if name == ".env.example":
        return False
    return any(fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_path, pat) for pat in SECRET_FILE_PATTERNS)


def is_binary_file(path: Path) -> bool:
    """Return True if extension is binary or initial bytes contain NUL."""
    if path.suffix.lower() in BINARY_EXTENSIONS:
        return True
    try:
        with path.open("rb") as fh:
            chunk = fh.read(2048)
        return b"\x00" in chunk
    except OSError:
        return True


def collect_repo_files(repo_root: Path, max_file_bytes: int = 512_000) -> list[RepoFileEntry]:
    """Walk repo_root, excluding binaries, vendor/generated dirs, secrets, and ignore patterns."""
    root_resolved = repo_root.resolve()
    ignore_patterns = _load_ignore_patterns(root_resolved)
    entries: list[RepoFileEntry] = []

    for dirpath, dirnames, filenames in os.walk(root_resolved):
        dirnames[:] = [
            d for d in sorted(dirnames)
            if d not in EXCLUDED_DIRS and not any(fnmatch.fnmatch(d, p) for p in ignore_patterns)
        ]
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if fpath.is_symlink():
                resolved = fpath.resolve()
                if not str(resolved).startswith(str(root_resolved)):
                    raise SecurityViolationError(f"Symlink escapes repository root: {fpath}")
                continue
            rel = fpath.relative_to(root_resolved).as_posix()
            if is_secret_file(rel):
                continue
            if any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(fname, p) for p in ignore_patterns):
                continue
            try:
                size = fpath.stat().st_size
            except OSError:
                continue
            if size > max_file_bytes or is_binary_file(fpath):
                continue
            data = fpath.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            entries.append(RepoFileEntry(rel_path=rel, abs_path=fpath, size_bytes=size, sha256=sha))

    return entries
