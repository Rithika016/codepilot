"""Commit-versioned incremental repository indexer."""

import hashlib
import math
import re
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import redact_secrets
from app.db import IndexRecord, Repository, Snapshot
from app.indexing.parser import detect_build_systems, parse_source_file
from app.ingestion.git_safe import collect_repo_files, validate_and_resolve_repo

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{1,}")


def compute_lightweight_embedding(text: str, dims: int = 32) -> list[float]:
    """Deterministic feature-hashed unit vector for lightweight semantic similarity."""
    vec = [0.0] * dims
    for token in _TOKEN_RE.findall(text.lower()):
        idx = int(hashlib.md5(token.encode("utf-8"), usedforsecurity=False).hexdigest(), 16) % dims
        vec[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 6) for v in vec]
    return vec


def index_repository(
    db: Session,
    repo: Repository,
    branch: str | None = None,
) -> Snapshot:
    """Validate Git repo, resolve HEAD commit, and incrementally index files."""
    settings = get_settings()
    target_branch = branch or repo.default_branch
    mirror_dir = Path(settings.repos_base_dir) / repo.id / "mirror"
    mirror_path, commit_sha = validate_and_resolve_repo(
        repo.source_url_or_path, target_branch, mirror_dir
    )

    existing = (
        db.query(Snapshot)
        .filter(Snapshot.repository_id == repo.id, Snapshot.commit_sha == commit_sha)
        .first()
    )
    if existing and existing.index_status == "INDEXED":
        return existing

    # Find previous indexed snapshot for incremental reuse
    prev_snapshot = (
        db.query(Snapshot)
        .filter(Snapshot.repository_id == repo.id, Snapshot.index_status == "INDEXED")
        .order_by(Snapshot.created_at.desc())
        .first()
    )
    prev_by_path: dict[str, IndexRecord] = {}
    if prev_snapshot:
        for rec in prev_snapshot.index_records:
            prev_by_path[rec.file_path] = rec

    entries = collect_repo_files(mirror_path)
    snapshot = existing or Snapshot(
        repository_id=repo.id,
        branch=target_branch,
        commit_sha=commit_sha,
        index_status="INDEXING",
    )
    if not existing:
        db.add(snapshot)
        db.flush()

    languages: set[str] = set()
    total_symbols = 0
    test_count = 0

    for entry in entries:
        prev_rec = prev_by_path.get(entry.rel_path)
        if prev_rec and prev_rec.file_hash == entry.sha256:
            record = IndexRecord(
                snapshot_id=snapshot.id,
                file_path=prev_rec.file_path,
                language=prev_rec.language,
                file_hash=prev_rec.file_hash,
                size_bytes=prev_rec.size_bytes,
                line_count=prev_rec.line_count,
                is_test=prev_rec.is_test,
                symbols_json=prev_rec.symbols_json,
                imports_json=prev_rec.imports_json,
                interfaces_json=prev_rec.interfaces_json,
                summary_text=prev_rec.summary_text,
                embedding_json=prev_rec.embedding_json,
            )
        else:
            raw_text = entry.abs_path.read_text(encoding="utf-8", errors="ignore")
            safe_text = redact_secrets(raw_text)
            parsed = parse_source_file(entry.rel_path, safe_text)
            emb = compute_lightweight_embedding(
                f"{entry.rel_path} {' '.join(s['name'] for s in parsed.symbols)} {safe_text[:2000]}"
            )
            record = IndexRecord(
                snapshot_id=snapshot.id,
                file_path=entry.rel_path,
                language=parsed.language,
                file_hash=entry.sha256,
                size_bytes=entry.size_bytes,
                line_count=parsed.line_count,
                is_test=parsed.is_test,
                symbols_json=parsed.symbols,
                imports_json=parsed.imports,
                interfaces_json=parsed.interfaces,
                summary_text=parsed.summary_text,
                embedding_json=emb,
            )
        db.add(record)
        languages.add(record.language)
        total_symbols += len(record.symbols_json)
        if record.is_test:
            test_count += 1

    snapshot.file_count = len(entries)
    snapshot.symbol_count = total_symbols
    snapshot.test_file_count = test_count
    snapshot.index_status = "INDEXED"

    repo.local_mirror_path = str(mirror_path)
    repo.last_indexed_commit = commit_sha
    repo.languages_json = sorted(languages)
    repo.build_systems_json = detect_build_systems([e.rel_path for e in entries])
    repo.status = "INDEXED"

    db.commit()
    db.refresh(snapshot)
    return snapshot
