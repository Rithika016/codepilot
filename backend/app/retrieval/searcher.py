"""Hybrid context retrieval: lexical, symbol, dependency-aware, semantic, budgeted."""

import math
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.logging import redact_secrets
from app.db import IndexRecord, Snapshot
from app.indexing.indexer import compute_lightweight_embedding

_QUERY_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}")


@dataclass
class RetrievedSnippet:
    """Cited repository context snippet within token budget."""

    file_path: str
    start_line: int
    end_line: int
    score: float
    reasons: list[str] = field(default_factory=list)
    content: str = ""
    estimated_tokens: int = 0

    @property
    def citation(self) -> str:
        return f"{self.file_path}:{self.start_line}-{self.end_line}"


def _cosine_sim(a: list[float] | None, b: list[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def lexical_search_files(
    repo_root: Path,
    terms: list[str],
    allowed_paths: set[str],
) -> dict[str, list[int]]:
    """Find matching line numbers per file using rg if available, else Python scan."""
    hits: dict[str, list[int]] = {}
    clean_terms = [t.lower() for t in terms if len(t) >= 2]
    if not clean_terms or not repo_root.exists():
        return hits

    rg_bin = shutil.which("rg")
    if rg_bin:
        pattern = "|".join(re.escape(t) for t in clean_terms[:8])
        proc = subprocess.run(
            [rg_bin, "-n", "-i", "--no-heading", pattern, str(repo_root)],
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
        )
        for line in proc.stdout.splitlines():
            parts = line.split(":", 2)
            if len(parts) >= 2:
                try:
                    rel = Path(parts[0]).resolve().relative_to(repo_root.resolve()).as_posix()
                    ln = int(parts[1])
                except (ValueError, OSError):
                    continue
                if rel in allowed_paths:
                    hits.setdefault(rel, []).append(ln)
        return hits

    for rel in allowed_paths:
        fpath = repo_root / rel
        if not fpath.is_file():
            continue
        try:
            lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for idx, text in enumerate(lines, start=1):
            low = text.lower()
            if any(t in low for t in clean_terms):
                hits.setdefault(rel, []).append(idx)
    return hits


def retrieve_context(
    db: Session,
    snapshot: Snapshot,
    repo_root: Path,
    query: str,
    *,
    max_tokens: int = 4000,
    top_k: int = 8,
) -> list[RetrievedSnippet]:
    """Retrieve ranked, cited code snippets within a strict context token budget."""
    records: list[IndexRecord] = (
        db.query(IndexRecord).filter(IndexRecord.snapshot_id == snapshot.id).all()
    )
    if not records:
        return []

    terms = [t.lower() for t in _QUERY_TOKEN_RE.findall(query)]
    query_emb = compute_lightweight_embedding(query)
    allowed_paths = {r.file_path for r in records}
    lex_hits = lexical_search_files(repo_root, terms, allowed_paths)

    scores: dict[str, float] = {}
    reasons: dict[str, list[str]] = {}
    matched_modules: set[str] = set()

    for rec in records:
        score = 0.0
        rec_reasons: list[str] = []

        path_low = rec.file_path.lower()
        if any(t in path_low for t in terms):
            score += 3.0
            rec_reasons.append("path_match")

        symbol_names = [str(s.get("name", "")).lower() for s in rec.symbols_json]
        sym_matches = sum(1 for t in terms if any(t in sn for sn in symbol_names))
        if sym_matches:
            score += 2.5 * sym_matches
            rec_reasons.append(f"symbol_match({sym_matches})")

        if rec.file_path in lex_hits:
            hit_count = min(len(lex_hits[rec.file_path]), 10)
            score += 1.5 + 0.3 * hit_count
            rec_reasons.append(f"lexical({len(lex_hits[rec.file_path])})")

        sem = _cosine_sim(rec.embedding_json, query_emb)
        if sem > 0.15:
            score += sem * 2.0
            rec_reasons.append(f"semantic({sem:.2f})")

        if score > 0:
            mod_name = Path(rec.file_path).stem.lower()
            matched_modules.add(mod_name)

        scores[rec.file_path] = score
        reasons[rec.file_path] = rec_reasons

    # Dependency-aware boost: boost files importing matched modules or tests for matched modules
    for rec in records:
        imports_low = " ".join(rec.imports_json).lower()
        if any(m in imports_low for m in matched_modules if len(m) >= 3):
            scores[rec.file_path] += 1.2
            reasons[rec.file_path].append("dependency_link")

    ranked = sorted(
        (r for r in records if scores.get(r.file_path, 0.0) > 0),
        key=lambda r: scores[r.file_path],
        reverse=True,
    )[:top_k]

    snippets: list[RetrievedSnippet] = []
    used_tokens = 0

    for rec in ranked:
        fpath = repo_root / rec.file_path
        if not fpath.is_file():
            continue
        lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        if not lines:
            continue
        hit_lines = lex_hits.get(rec.file_path, [])
        if hit_lines:
            center = hit_lines[0]
            start = max(1, center - 15)
            end = min(len(lines), center + 35)
        else:
            start = 1
            end = min(len(lines), 60)

        snippet_text = redact_secrets("\n".join(lines[start - 1 : end]))
        est_tokens = max(1, len(snippet_text) // 4)
        if used_tokens + est_tokens > max_tokens:
            remaining_chars = (max_tokens - used_tokens) * 4
            if remaining_chars < 120:
                break
            snippet_text = snippet_text[:remaining_chars]
            est_tokens = max(1, len(snippet_text) // 4)

        used_tokens += est_tokens
        snippets.append(
            RetrievedSnippet(
                file_path=rec.file_path,
                start_line=start,
                end_line=end,
                score=round(scores[rec.file_path], 3),
                reasons=reasons[rec.file_path],
                content=snippet_text,
                estimated_tokens=est_tokens,
            )
        )

    return snippets
