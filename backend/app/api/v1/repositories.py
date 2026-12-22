"""Repository management and indexing endpoints."""

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, ConflictError, NotFoundError
from app.core.security import get_current_user, record_audit_event, require_role
from app.db import IndexRecord, Repository, Snapshot, User, get_db
from app.indexing.indexer import index_repository
from app.ingestion.git_safe import validate_git_ref

router = APIRouter(prefix="/repositories", tags=["repositories"])


class CreateRepoRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    source_url_or_path: str = Field(min_length=1, max_length=1024)
    default_branch: str = Field(default="main", min_length=1, max_length=128)


class RepoResponse(BaseModel):
    id: str
    name: str
    source_url_or_path: str
    default_branch: str
    last_indexed_commit: str | None
    languages: list[str]
    build_systems: list[str]
    status: str


def _to_repo_response(r: Repository) -> RepoResponse:
    return RepoResponse(
        id=r.id,
        name=r.name,
        source_url_or_path=r.source_url_or_path,
        default_branch=r.default_branch,
        last_indexed_commit=r.last_indexed_commit,
        languages=r.languages_json,
        build_systems=r.build_systems_json,
        status=r.status,
    )


@router.post("", response_model=RepoResponse, status_code=status.HTTP_201_CREATED)
def connect_repository(
    req: CreateRepoRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("developer", "admin")),
) -> RepoResponse:
    validate_git_ref(req.default_branch)
    existing = (
        db.query(Repository)
        .filter(Repository.owner_id == user.id, Repository.name == req.name)
        .first()
    )
    if existing:
        raise ConflictError(f"Repository {req.name!r} already exists")
    repo = Repository(
        owner_id=user.id,
        name=req.name,
        source_url_or_path=req.source_url_or_path,
        default_branch=req.default_branch,
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)
    record_audit_event(db, actor_id=user.id, action="repo.connected", resource_type="repository", resource_id=repo.id)
    return _to_repo_response(repo)


@router.get("")
def list_repositories(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    q = db.query(Repository)
    if user.role != "admin":
        q = q.filter(Repository.owner_id == user.id)
    total = q.count()
    items = q.order_by(Repository.created_at.desc()).offset(offset).limit(limit).all()
    return {"items": [_to_repo_response(r).model_dump() for r in items], "total": total, "limit": limit, "offset": offset}


@router.get("/{repo_id}", response_model=RepoResponse)
def get_repository(
    repo_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RepoResponse:
    repo = db.query(Repository).filter(Repository.id == repo_id).first()
    if not repo:
        raise NotFoundError(f"Repository {repo_id} not found")
    if user.role != "admin" and repo.owner_id != user.id:
        raise AuthorizationError("Access denied to repository")
    return _to_repo_response(repo)


@router.post("/{repo_id}/index")
def trigger_index(
    repo_id: str,
    branch: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("developer", "admin")),
) -> dict[str, object]:
    repo = db.query(Repository).filter(Repository.id == repo_id).first()
    if not repo:
        raise NotFoundError(f"Repository {repo_id} not found")
    if user.role != "admin" and repo.owner_id != user.id:
        raise AuthorizationError("Access denied to repository")
    snap = index_repository(db, repo, branch=branch)
    record_audit_event(
        db,
        actor_id=user.id,
        action="repo.indexed",
        resource_type="snapshot",
        resource_id=snap.id,
        details={"commit_sha": snap.commit_sha, "file_count": snap.file_count},
    )
    return {
        "snapshot_id": snap.id,
        "commit_sha": snap.commit_sha,
        "branch": snap.branch,
        "file_count": snap.file_count,
        "symbol_count": snap.symbol_count,
        "test_file_count": snap.test_file_count,
        "index_status": snap.index_status,
    }


@router.get("/{repo_id}/files")
def list_indexed_files(
    repo_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    repo = db.query(Repository).filter(Repository.id == repo_id).first()
    if not repo:
        raise NotFoundError(f"Repository {repo_id} not found")
    if user.role != "admin" and repo.owner_id != user.id:
        raise AuthorizationError("Access denied to repository")
    snap = (
        db.query(Snapshot)
        .filter(Snapshot.repository_id == repo.id, Snapshot.index_status == "INDEXED")
        .order_by(Snapshot.created_at.desc())
        .first()
    )
    if not snap:
        return {"items": [], "total": 0, "commit_sha": None}
    q = db.query(IndexRecord).filter(IndexRecord.snapshot_id == snap.id)
    total = q.count()
    recs = q.order_by(IndexRecord.file_path.asc()).offset(offset).limit(limit).all()
    return {
        "commit_sha": snap.commit_sha,
        "total": total,
        "items": [
            {
                "file_path": r.file_path,
                "language": r.language,
                "line_count": r.line_count,
                "is_test": r.is_test,
                "symbol_count": len(r.symbols_json),
            }
            for r in recs
        ],
    }
