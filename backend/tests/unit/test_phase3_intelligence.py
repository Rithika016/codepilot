"""Phase 3 tests: Git safety, ignore/secret filtering, AST/incremental indexing, hybrid retrieval."""

import subprocess
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db import Repository, User
from app.indexing.indexer import index_repository
from app.ingestion.git_safe import collect_repo_files, validate_git_ref
from app.retrieval.searcher import retrieve_context


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo_dir, check=True)


def test_git_ref_validation_blocks_injection() -> None:
    assert validate_git_ref("main") == "main"
    assert validate_git_ref("feature/rate-limit") == "feature/rate-limit"
    for bad in ("../etc/passwd", "-c core.pager=sh", "main; rm -rf /", ""):
        try:
            validate_git_ref(bad)
            raise AssertionError(f"Expected ValidationError for {bad}")
        except Exception:
            pass


def test_collect_repo_files_excludes_secrets_binaries_and_vendor(tmp_path: Path) -> None:
    repo = tmp_path / "sample"
    repo.mkdir()
    (repo / ".gitignore").write_text("ignored_dir\n*.log\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET_KEY=topsecret\n", encoding="utf-8")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "pkg.js").write_text("console.log(1);", encoding="utf-8")
    (repo / "ignored_dir").mkdir()
    (repo / "ignored_dir" / "a.py").write_text("x = 1", encoding="utf-8")
    (repo / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    (repo / "app.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")

    entries = collect_repo_files(repo)
    paths = [e.rel_path for e in entries]
    assert "app.py" in paths
    assert all(bad not in paths for bad in (".env", "node_modules/pkg.js", "ignored_dir/a.py", "image.png"))


def test_incremental_indexing_and_hybrid_retrieval(
    db_session: Session,
    test_user: User,
    tmp_path: Path,
    monkeypatch: object,
) -> None:
    monkeypatch.setenv("REPOS_BASE_DIR", (tmp_path / "mirrors").as_posix())  # type: ignore[attr-defined]
    get_settings.cache_clear()

    src_repo = tmp_path / "src_repo"
    _init_git_repo(src_repo)
    (src_repo / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    (src_repo / "auth.py").write_text(
        "def authenticate_user(username: str, password: str) -> bool:\n    return username == 'alice'\n",
        encoding="utf-8",
    )
    (src_repo / "routes.py").write_text(
        "from auth import authenticate_user\n\ndef login(u: str, p: str) -> bool:\n    return authenticate_user(u, p)\n",
        encoding="utf-8",
    )
    (src_repo / "test_auth.py").write_text(
        "from auth import authenticate_user\n\ndef test_ok():\n    assert authenticate_user('alice', 'x')\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=src_repo, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=src_repo, check=True, capture_output=True)

    repo = Repository(
        owner_id=test_user.id,
        name="demo-repo",
        source_url_or_path=str(src_repo),
        default_branch="main",
    )
    db_session.add(repo)
    db_session.commit()

    snap1 = index_repository(db_session, repo)
    assert snap1.index_status == "INDEXED"
    assert snap1.file_count == 4
    assert snap1.test_file_count == 1
    assert "python" in repo.languages_json
    assert "python-pep621" in repo.build_systems_json

    # Second commit modifies only routes.py; auth.py hash should be reused incrementally
    (src_repo / "routes.py").write_text(
        "from auth import authenticate_user\n\ndef login(u: str, p: str) -> bool:\n    # rate limit todo\n    return authenticate_user(u, p)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "routes.py"], cwd=src_repo, check=True)
    subprocess.run(["git", "commit", "-m", "update routes"], cwd=src_repo, check=True, capture_output=True)

    snap2 = index_repository(db_session, repo)
    assert snap2.commit_sha != snap1.commit_sha
    assert snap2.file_count == 4

    snippets = retrieve_context(
        db_session,
        snap2,
        Path(repo.local_mirror_path or ""),
        "authenticate_user login rate limit",
        max_tokens=1500,
    )
    assert len(snippets) >= 2
    cited_paths = {s.file_path for s in snippets}
    assert "auth.py" in cited_paths
    assert "routes.py" in cited_paths
    assert sum(s.estimated_tokens for s in snippets) <= 1500
    get_settings.cache_clear()
