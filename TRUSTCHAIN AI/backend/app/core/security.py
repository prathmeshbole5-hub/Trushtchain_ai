import hashlib
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session, joinedload
from app.core.config import settings
from app.database.session import get_db
from app.models.security import OrganizationMembership, User

ph = PasswordHasher()

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "Super Admin": {
        "create_investigation",
        "upload_document",
        "run_audit",
        "view_results",
        "edit_findings",
        "review_findings",
        "approve_investigation",
        "manage_users",
        "manage_org",
        "export_reports",
        "view_monitoring",
    },
    "Organization Admin": {
        "create_investigation",
        "upload_document",
        "run_audit",
        "view_results",
        "edit_findings",
        "review_findings",
        "approve_investigation",
        "manage_users",
        "manage_org",
        "export_reports",
        "view_monitoring",
    },
    "Auditor": {
        "create_investigation",
        "upload_document",
        "run_audit",
        "view_results",
        "edit_findings",
        "export_reports",
    },
    "Reviewer": {
        "view_results",
        "review_findings",
        "approve_investigation",
        "export_reports",
    },
    "Viewer": {
        "view_results",
    },
}


class RateLimiter:
    """In-memory sliding-window rate limiter for auth and sensitive endpoints."""

    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = defaultdict(list)

    def check(self, key: str, max_requests: int, window_seconds: int = 60) -> None:
        now = time.time()
        cutoff = now - window_seconds
        recent = [t for t in self._hits[key] if t > cutoff]
        if len(recent) >= max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again shortly.",
            )
        recent.append(now)
        self._hits[key] = recent

    def reset(self) -> None:
        self._hits.clear()


rate_limiter = RateLimiter()


def hash_password(password: str) -> str:
    return ph.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return ph.verify(password_hash, plain_password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(user_id: str, email: str, is_super_admin: bool = False, expires_minutes: Optional[int] = None) -> str:
    exp_mins = expires_minutes if expires_minutes is not None else settings.ACCESS_TOKEN_EXPIRE_MINUTES
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "is_super_admin": is_super_admin,
        "type": "access",
        "jti": secrets.token_hex(8),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=exp_mins)).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        if not isinstance(payload, dict) or payload.get("type") != "access" or not payload.get("sub"):
            raise HTTPException(status_code=401, detail="Invalid token type.")
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Access token has expired.")
    except (jwt.InvalidTokenError, jwt.PyJWTError):
        raise HTTPException(status_code=401, detail="Invalid authentication token.")


@dataclass
class AuthContext:
    user: User
    organization_id: str
    role: str
    permissions: set[str]


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token: Optional[str] = None
    auth_header = request.headers.get("Authorization")
    using_cookie = False

    if auth_header and auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    elif request.cookies.get("tc_access_token"):
        token = request.cookies.get("tc_access_token")
        using_cookie = True

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    # CSRF double-submit check for state-changing cookie-authenticated browser requests
    if (
        using_cookie
        and settings.CSRF_ENABLED
        and request.method in ("POST", "PUT", "PATCH", "DELETE")
    ):
        csrf_cookie = request.cookies.get("tc_csrf_token")
        csrf_header = request.headers.get("X-CSRF-Token")
        if (
            not csrf_cookie
            or not csrf_header
            or not secrets.compare_digest(csrf_cookie.encode("utf-8"), csrf_header.encode("utf-8"))
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF validation failed.",
            )

    payload = decode_access_token(token)
    user_id = payload.get("sub")
    try:
        user = (
            db.query(User)
            .options(joinedload(User.memberships).joinedload(OrganizationMembership.organization))
            .filter(User.id == user_id)
            .first()
        )
    except (OperationalError, DBAPIError):
        # Recover transparently once from stale pooled connection without paying per-checkout pool_pre_ping RTT
        db.rollback()
        db.invalidate()
        user = (
            db.query(User)
            .options(joinedload(User.memberships).joinedload(OrganizationMembership.organization))
            .filter(User.id == user_id)
            .first()
        )
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User account not found or inactive.")
    return user


def get_auth_context(
    request: Request,
    x_organization_id: Optional[str] = Header(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuthContext:
    memberships = list(user.memberships or [])
    if not memberships:
        memberships = (
            db.query(OrganizationMembership)
            .filter(OrganizationMembership.user_id == user.id)
            .all()
        )

    if user.is_super_admin:
        org_id = x_organization_id or (memberships[0].organization_id if memberships else "ORG-DEFAULT")
        return AuthContext(
            user=user,
            organization_id=org_id,
            role="Super Admin",
            permissions=ROLE_PERMISSIONS["Super Admin"],
        )

    if not memberships:
        raise HTTPException(status_code=403, detail="User does not belong to any organization.")

    if x_organization_id:
        match = next((m for m in memberships if m.organization_id == x_organization_id), None)
        if not match:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: you are not a member of the requested organization.",
            )
        chosen = match
    else:
        chosen = memberships[0]

    perms = ROLE_PERMISSIONS.get(chosen.role, set())
    return AuthContext(
        user=user,
        organization_id=chosen.organization_id,
        role=chosen.role,
        permissions=perms,
    )


def require_permission(permission: str):
    def _checker(ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
        if permission not in ctx.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions: '{permission}' required (current role: {ctx.role}).",
            )
        return ctx

    return _checker
