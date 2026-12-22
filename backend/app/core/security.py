"""Authentication, RBAC, rate limiting, idempotency, and audit logging."""

import base64
import hashlib
import hmac
import json
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    RateLimitError,
)
from app.db import AuditEvent, IdempotencyRecord, User, get_db

_RATE_WINDOWS: dict[str, deque[float]] = defaultdict(deque)


def hash_api_key(raw_key: str) -> str:
    """SHA-256 hex digest of an API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def create_access_token(user_id: str, username: str, role: str) -> str:
    """Create a signed HMAC-SHA256 bearer token (compact JWT-style payload)."""
    settings = get_settings()
    exp = int(time.time()) + settings.access_token_expire_minutes * 60
    payload = json.dumps({"sub": user_id, "username": username, "role": role, "exp": exp}, separators=(",", ":"))
    b64_payload = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(settings.jwt_secret.encode("utf-8"), b64_payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64_payload}.{sig}"


def verify_access_token(token: str) -> dict[str, Any]:
    """Verify HMAC-SHA256 bearer token using constant-time comparison."""
    settings = get_settings()
    parts = token.split(".")
    if len(parts) != 2:
        raise AuthenticationError("Malformed bearer token")
    b64_payload, sig = parts
    expected_sig = hmac.new(
        settings.jwt_secret.encode("utf-8"), b64_payload.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        raise AuthenticationError("Invalid bearer token signature")
    padded = b64_payload + "=" * (-len(b64_payload) % 4)
    data: dict[str, Any] = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    if int(data.get("exp", 0)) < int(time.time()):
        raise AuthenticationError("Bearer token expired")
    return data


def _check_rate_limit(identity: str) -> None:
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    now = time.monotonic()
    q = _RATE_WINDOWS[identity]
    while q and now - q[0] > 60.0:
        q.popleft()
    if len(q) >= settings.rate_limit_requests_per_minute:
        raise RateLimitError("Rate limit exceeded; retry after 60 seconds")
    q.append(now)


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> User:
    """Authenticate request via Bearer token or X-API-Key, or dev default if auth disabled."""
    settings = get_settings()
    client_ip = request.client.host if request.client else "unknown"

    if not settings.auth_enabled:
        _check_rate_limit(client_ip)
        user = db.query(User).filter(User.username == "dev-local").first()
        if not user:
            user = User(username="dev-local", email="dev@local", role="admin", is_active=True)
            db.add(user)
            db.commit()
            db.refresh(user)
        return user

    user: User | None = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        claims = verify_access_token(token)
        user = db.query(User).filter(User.id == claims["sub"], User.is_active.is_(True)).first()
    elif x_api_key:
        key_hash = hash_api_key(x_api_key)
        user = db.query(User).filter(User.api_key_hash == key_hash, User.is_active.is_(True)).first()
        if not user:
            configured: dict[str, dict[str, str]] = json.loads(settings.api_keys_json or "{}")
            for raw_k, info in configured.items():
                if hmac.compare_digest(raw_k, x_api_key):
                    uname = info.get("username", "api-user")
                    user = db.query(User).filter(User.username == uname).first()
                    if not user:
                        user = User(
                            username=uname,
                            email=f"{uname}@codepilot.local",
                            role=info.get("role", "developer"),
                            api_key_hash=key_hash,
                            is_active=True,
                        )
                        db.add(user)
                        db.commit()
                        db.refresh(user)
                    break

    if not user:
        raise AuthenticationError("Valid Bearer token or X-API-Key required")

    _check_rate_limit(f"{user.id}:{client_ip}")
    return user


def require_role(*allowed_roles: str) -> Any:
    """FastAPI dependency enforcing user role."""
    def _dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise AuthorizationError(f"Role {user.role!r} lacks permission; requires {allowed_roles}")
        return user
    return _dep


def record_audit_event(
    db: Session,
    *,
    actor_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    outcome: str = "SUCCESS",
    ip_address: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    """Persist an immutable AuditEvent."""
    evt = AuditEvent(
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        ip_address=ip_address,
        details_json=details or {},
    )
    db.add(evt)
    db.commit()
    db.refresh(evt)
    return evt


def check_idempotency(
    db: Session, key: str | None, endpoint: str, payload_dict: dict[str, Any]
) -> dict[str, Any] | None:
    """Return cached response if Idempotency-Key matches, or raise ConflictError on payload mismatch."""
    if not key:
        return None
    req_hash = hashlib.sha256(json.dumps(payload_dict, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    existing = (
        db.query(IdempotencyRecord)
        .filter(IdempotencyRecord.key == key, IdempotencyRecord.endpoint == endpoint)
        .first()
    )
    if not existing:
        return None
    if existing.request_hash != req_hash:
        raise ConflictError("Idempotency-Key reused with different request payload")
    return existing.response_body_json


def save_idempotency(
    db: Session,
    key: str | None,
    endpoint: str,
    payload_dict: dict[str, Any],
    status_code: int,
    response_body: dict[str, Any],
) -> None:
    """Persist idempotency record for future replays."""
    if not key:
        return
    req_hash = hashlib.sha256(json.dumps(payload_dict, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    rec = IdempotencyRecord(
        key=key,
        endpoint=endpoint,
        request_hash=req_hash,
        response_status=status_code,
        response_body_json=response_body,
    )
    db.add(rec)
    db.commit()
