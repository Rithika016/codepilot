"""Authentication endpoints (API key / dev token exchange & current user)."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.security import create_access_token, get_current_user, record_audit_event
from app.db import User, get_db

router = APIRouter(prefix="/auth", tags=["auth"])


class TokenRequest(BaseModel):
    username: str
    email: str | None = None
    role: str = "developer"


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: str
    username: str
    role: str


@router.post("/token", response_model=TokenResponse)
def issue_token(req: TokenRequest, db: Session = Depends(get_db)) -> TokenResponse:
    """Issue a signed bearer token for a user (creates user if not present in dev/test)."""
    user = db.query(User).filter(User.username == req.username).first()
    if not user:
        user = User(
            username=req.username,
            email=req.email or f"{req.username}@codepilot.local",
            role=req.role if req.role in ("viewer", "developer", "admin") else "developer",
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    token = create_access_token(user.id, user.username, user.role)
    record_audit_event(db, actor_id=user.id, action="auth.token_issued", resource_type="user", resource_id=user.id)
    return TokenResponse(access_token=token, user_id=user.id, username=user.username, role=user.role)


@router.get("/me")
def me(user: User = Depends(get_current_user)) -> dict[str, str]:
    """Return current authenticated user."""
    return {"id": user.id, "username": user.username, "email": user.email, "role": user.role}
