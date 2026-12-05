import json
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import inspect as sa_inspect, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session, joinedload
from app.core.config import settings
from app.core.observability import metrics_collector, redact_sensitive_text
from app.core.security import (
    AuthContext,
    create_access_token,
    get_auth_context,
    get_current_user,
    hash_password,
    hash_token,
    rate_limiter,
    require_permission,
    verify_password,
)
from app.database.session import get_db
from app.models.audit import Audit
from app.models.investigation import Investigation
from app.models.security import (
    BackgroundTaskRecord,
    IntegrityCheckpoint,
    Organization,
    OrganizationMembership,
    PasswordResetToken,
    RefreshTokenRecord,
    ROLES,
    User,
)
from app.services.anchoring.coordinator import resolve_checkpoint_organization_id
from app.services.anchoring.manifest import verify_checkpoint_hmac, verify_manifest_integrity
from app.services.benchmark_service import benchmark_service
from app.services.integrity_service import integrity_service
from app.services.organization_event_service import organization_event_service
from app.services.storage_service import storage_service
from app.services.task_queue_service import task_queue_service

router = APIRouter()
logger = logging.getLogger("trustchain.observability")


class RegisterIn(BaseModel):
    email: str = Field(..., min_length=5, max_length=256)
    full_name: str = Field(..., min_length=2, max_length=256)
    password: str = Field(..., min_length=8, max_length=128)
    organization_name: Optional[str] = None


class LoginIn(BaseModel):
    email: str
    password: str


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=8, max_length=128)


class ResetRequestIn(BaseModel):
    email: str


class ResetConfirmIn(BaseModel):
    reset_token: str
    new_password: str = Field(..., min_length=8, max_length=128)


class OrgCreateIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=256)
    retention_days: int = Field(default=365, ge=1, le=3650)


class MemberInviteIn(BaseModel):
    email: str
    full_name: Optional[str] = None
    role: str = "Auditor"


class RetentionUpdateIn(BaseModel):
    retention_days: int = Field(..., ge=1, le=3650)


class IntegrityVerifyIn(BaseModel):
    scope_id: str
    scope_type: Optional[str] = None


def _set_auth_cookies(response: Response, access_token: str, refresh_token: str, csrf_token: str) -> None:
    response.set_cookie(
        "tc_access_token",
        access_token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    response.set_cookie(
        "tc_refresh_token",
        refresh_token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
    )
    response.set_cookie(
        "tc_csrf_token",
        csrf_token,
        httponly=False,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
    )


def _user_profile_payload(db: Session, user: User) -> dict:
    if "memberships" not in sa_inspect(user).unloaded:
        memberships = list(user.memberships or [])
    else:
        memberships = (
            db.query(OrganizationMembership)
            .options(joinedload(OrganizationMembership.organization))
            .filter(OrganizationMembership.user_id == user.id)
            .all()
        )
    orgs = []
    for m in memberships:
        org = m.organization
        if org is None and m.organization_id:
            org = db.query(Organization).filter(Organization.id == m.organization_id).first()
        if org:
            orgs.append(
                {
                    "organization_id": org.id,
                    "name": org.name,
                    "slug": org.slug,
                    "role": m.role,
                    "retention_days": org.retention_days,
                }
            )
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "is_super_admin": user.is_super_admin,
        "onboarding_completed": bool(user.onboarding_completed),
        "onboarding_skipped": bool(user.onboarding_skipped),
        "onboarding_step": int(user.onboarding_step or 0),
        "organizations": orgs,
    }


# --- AUTHENTICATION ---


@router.post("/api/auth/register")
def register(payload: RegisterIn, response: Response, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=400, detail="An account with this email already exists.")

    is_first_user = db.query(User).count() == 0
    user = User(
        id=f"USR-{uuid.uuid4().hex[:8].upper()}",
        email=email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        is_active=True,
        is_super_admin=is_first_user,
    )
    db.add(user)

    if payload.organization_name:
        org_id = f"ORG-{uuid.uuid4().hex[:8].upper()}"
        slug = f"{org_id.lower()}"
        org = Organization(
            id=org_id,
            name=payload.organization_name.strip(),
            slug=slug,
            retention_days=settings.DEFAULT_RETENTION_DAYS,
        )
        db.add(org)
        role = "Organization Admin"
    else:
        org_id = "ORG-DEFAULT"
        if not db.query(Organization).filter(Organization.id == org_id).first():
            db.add(
                Organization(
                    id=org_id,
                    name="Default Workspace Organization",
                    slug="default-org",
                    retention_days=settings.DEFAULT_RETENTION_DAYS,
                )
            )
        role = "Organization Admin" if is_first_user else "Auditor"

    db.add(
        OrganizationMembership(
            id=str(uuid.uuid4()),
            user_id=user.id,
            organization_id=org_id,
            role="Super Admin" if is_first_user else role,
        )
    )
    db.commit()

    access = create_access_token(user.id, user.email, user.is_super_admin)
    raw_refresh = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    db.add(
        RefreshTokenRecord(
            id=str(uuid.uuid4()),
            user_id=user.id,
            token_hash=hash_token(raw_refresh),
            expires_at=datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        )
    )
    db.commit()
    _set_auth_cookies(response, access, raw_refresh, csrf)

    return {
        "access_token": access,
        "csrf_token": csrf,
        "user": _user_profile_payload(db, user),
    }


@router.post("/api/auth/login")
def login(payload: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    client_ip = request.client.host if request.client else "unknown"
    rate_limiter.check(f"login:{client_ip}", max_requests=settings.RATE_LIMIT_LOGIN_PER_MIN, window_seconds=60)

    email = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    now = datetime.now(timezone.utc)
    if user.locked_until and user.locked_until.replace(tzinfo=timezone.utc) > now:
        raise HTTPException(status_code=429, detail="Account temporarily locked due to failed attempts.")

    if not verify_password(payload.password, user.password_hash):
        user.failed_login_attempts += 1
        if user.failed_login_attempts >= 5:
            user.locked_until = now + timedelta(minutes=5)
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    user.failed_login_attempts = 0
    user.locked_until = None

    access = create_access_token(user.id, user.email, user.is_super_admin)
    raw_refresh = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    db.add(
        RefreshTokenRecord(
            id=str(uuid.uuid4()),
            user_id=user.id,
            token_hash=hash_token(raw_refresh),
            expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        )
    )
    db.commit()
    _set_auth_cookies(response, access, raw_refresh, csrf)

    return {
        "access_token": access,
        "csrf_token": csrf,
        "user": _user_profile_payload(db, user),
    }


@router.post("/api/auth/refresh")
def refresh_session(request: Request, response: Response, db: Session = Depends(get_db)):
    raw_refresh = request.cookies.get("tc_refresh_token")
    if not raw_refresh:
        raise HTTPException(status_code=401, detail="Refresh token missing.")
    rec = db.query(RefreshTokenRecord).filter(RefreshTokenRecord.token_hash == hash_token(raw_refresh)).first()
    now = datetime.now(timezone.utc)
    if not rec or rec.revoked or rec.expires_at.replace(tzinfo=timezone.utc) < now:
        raise HTTPException(status_code=401, detail="Refresh token invalid or expired.")

    user = db.query(User).filter(User.id == rec.user_id).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User inactive.")

    rec.revoked = True
    new_refresh = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    db.add(
        RefreshTokenRecord(
            id=str(uuid.uuid4()),
            user_id=user.id,
            token_hash=hash_token(new_refresh),
            expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        )
    )
    db.commit()

    access = create_access_token(user.id, user.email, user.is_super_admin)
    _set_auth_cookies(response, access, new_refresh, csrf)
    return {"access_token": access, "csrf_token": csrf}


@router.post("/api/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    raw_refresh = request.cookies.get("tc_refresh_token")
    if raw_refresh:
        rec = db.query(RefreshTokenRecord).filter(RefreshTokenRecord.token_hash == hash_token(raw_refresh)).first()
        if rec:
            rec.revoked = True
            db.commit()
    response.delete_cookie(
        "tc_access_token",
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
    )
    response.delete_cookie(
        "tc_refresh_token",
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
    )
    response.delete_cookie(
        "tc_csrf_token",
        httponly=False,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
    )
    return {"logged_out": True}


@router.get("/api/auth/me")
def get_me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _user_profile_payload(db, user)


@router.post("/api/auth/change-password")
def change_password(
    payload: ChangePasswordIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    user.password_hash = hash_password(payload.new_password)
    db.commit()
    return {"changed": True}


@router.post("/api/auth/password-reset-request")
def request_password_reset(payload: ResetRequestIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.strip().lower()).first()
    if not user:
        return {"requested": True, "note": "If the email exists, a reset token has been generated."}
    raw = secrets.token_urlsafe(24)
    db.add(
        PasswordResetToken(
            id=str(uuid.uuid4()),
            user_id=user.id,
            token_hash=hash_token(raw),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
    )
    db.commit()
    # Returned only in development mode for local testing
    return {
        "requested": True,
        "dev_reset_token": raw if settings.ENVIRONMENT == "development" else None,
    }


@router.post("/api/auth/password-reset-confirm")
def confirm_password_reset(payload: ResetConfirmIn, db: Session = Depends(get_db)):
    rec = db.query(PasswordResetToken).filter(PasswordResetToken.token_hash == hash_token(payload.reset_token)).first()
    now = datetime.now(timezone.utc)
    if not rec or rec.used or rec.expires_at.replace(tzinfo=timezone.utc) < now:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token.")
    user = db.query(User).filter(User.id == rec.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    user.password_hash = hash_password(payload.new_password)
    rec.used = True
    db.commit()
    return {"reset": True}


# --- ORGANIZATIONS & RBAC ---


@router.get("/api/organizations")
def list_organizations(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _user_profile_payload(db, user)["organizations"]


@router.post("/api/organizations")
def create_organization(
    payload: OrgCreateIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    org_id = f"ORG-{uuid.uuid4().hex[:8].upper()}"
    org = Organization(
        id=org_id,
        name=payload.name.strip(),
        slug=org_id.lower(),
        retention_days=payload.retention_days,
    )
    db.add(org)
    db.add(
        OrganizationMembership(
            id=str(uuid.uuid4()),
            user_id=user.id,
            organization_id=org_id,
            role="Organization Admin",
        )
    )
    db.commit()
    return {"id": org.id, "name": org.name, "slug": org.slug, "retention_days": org.retention_days}


@router.get("/api/organizations/{org_id}/members")
def list_org_members(
    org_id: str,
    ctx: AuthContext = Depends(require_permission("manage_users")),
    db: Session = Depends(get_db),
):
    if ctx.organization_id != org_id and not ctx.user.is_super_admin:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    rows = db.query(OrganizationMembership).filter(OrganizationMembership.organization_id == org_id).all()
    out = []
    for m in rows:
        u = db.query(User).filter(User.id == m.user_id).first()
        if u:
            out.append(
                {
                    "membership_id": m.id,
                    "user_id": u.id,
                    "email": u.email,
                    "full_name": u.full_name,
                    "role": m.role,
                    "created_at": m.created_at,
                }
            )
    return out


@router.post("/api/organizations/{org_id}/members")
def add_org_member(
    org_id: str,
    payload: MemberInviteIn,
    ctx: AuthContext = Depends(require_permission("manage_users")),
    db: Session = Depends(get_db),
):
    if ctx.organization_id != org_id and not ctx.user.is_super_admin:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    if payload.role not in ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role. Allowed: {ROLES}")

    email = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user:
        user = User(
            id=f"USR-{uuid.uuid4().hex[:8].upper()}",
            email=email,
            full_name=(payload.full_name or email.split("@")[0]).strip(),
            password_hash=hash_password(secrets.token_urlsafe(16)),
            is_active=True,
        )
        db.add(user)
        db.commit()

    existing = (
        db.query(OrganizationMembership)
        .filter(OrganizationMembership.user_id == user.id, OrganizationMembership.organization_id == org_id)
        .first()
    )
    if existing:
        existing.role = payload.role
    else:
        db.add(
            OrganizationMembership(
                id=str(uuid.uuid4()),
                user_id=user.id,
                organization_id=org_id,
                role=payload.role,
            )
        )
    db.commit()
    return {"user_id": user.id, "email": user.email, "role": payload.role}


@router.delete("/api/organizations/{org_id}/members/{membership_id}")
def remove_org_member(
    org_id: str,
    membership_id: str,
    ctx: AuthContext = Depends(require_permission("manage_users")),
    db: Session = Depends(get_db),
):
    if ctx.organization_id != org_id and not ctx.user.is_super_admin:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    m = (
        db.query(OrganizationMembership)
        .filter(OrganizationMembership.id == membership_id, OrganizationMembership.organization_id == org_id)
        .first()
    )
    if not m:
        raise HTTPException(status_code=404, detail="Membership not found.")
    db.delete(m)
    db.commit()
    return {"deleted": True}


@router.patch("/api/organizations/{org_id}/retention")
def update_retention(
    org_id: str,
    payload: RetentionUpdateIn,
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    if ctx.organization_id != org_id and not ctx.user.is_super_admin:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found.")
    org.retention_days = payload.retention_days
    db.commit()
    return {"organization_id": org.id, "retention_days": org.retention_days}


@router.delete("/api/audits/{audit_id}")
def controlled_delete_audit(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    audit = db.query(Audit).filter(Audit.id == audit_id, Audit.organization_id == ctx.organization_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="Audit not found in active organization.")
    file_path = audit.file_path
    filename = audit.document_filename
    try:
        with integrity_service.lock_scope_for_events(db, "organization", ctx.organization_id):
            db.delete(audit)
            db.flush()
            organization_event_service.record_event(
                db,
                organization_id=ctx.organization_id,
                event_type="document_deleted_retention",
                actor=ctx.user.email,
                message=f"Controlled deletion executed for {filename} ({audit_id})",
                details={"deleted_audit_id": audit_id, "document_filename": filename},
                commit=False,
            )
            db.commit()
    except Exception:
        db.rollback()
        raise
    storage_service.delete_document(file_path)
    return {"deleted": True, "audit_id": audit_id}


# --- TAMPER-EVIDENT INTEGRITY ---


@router.get("/api/integrity/{audit_id}")
def get_audit_integrity(
    audit_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    audit = db.query(Audit).filter(Audit.id == audit_id, Audit.organization_id == ctx.organization_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="Audit not found in active organization.")
    return integrity_service.verify_audit_chain(db, audit_id)


@router.get("/api/integrity/investigations/{investigation_id}")
def get_investigation_integrity(
    investigation_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    inv = (
        db.query(Investigation)
        .filter(Investigation.id == investigation_id, Investigation.organization_id == ctx.organization_id)
        .first()
    )
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found in active organization.")
    return integrity_service.verify_investigation_chain(db, investigation_id)


@router.get("/api/organizations/{organization_id}/events")
def list_organization_events(
    organization_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    if ctx.organization_id != organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    events = organization_event_service.list_events(db, organization_id)
    return [
        {
            "id": e.id,
            "organization_id": e.organization_id,
            "event_type": e.event_type,
            "actor": e.actor,
            "message": e.message,
            "details": e.details or {},
            "timestamp": e.timestamp.isoformat(),
            "sequence_number": e.sequence_number,
            "previous_hash": e.previous_hash,
            "current_hash": e.current_hash,
        }
        for e in events
    ]


@router.get("/api/integrity/organizations/{organization_id}")
def get_organization_integrity(
    organization_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    if ctx.organization_id != organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    return integrity_service.verify_organization_chain(db, organization_id)


def _verify_scope_belongs_to_org(
    db: Session, scope_id: str, org_id: str, scope_type: Optional[str] = None
) -> str:
    if scope_type is not None and scope_type not in ("audit", "investigation", "organization"):
        raise HTTPException(status_code=400, detail="Unsupported integrity scope_type.")

    if scope_id == org_id:
        if scope_type in ("audit", "investigation"):
            raise HTTPException(
                status_code=400,
                detail="Organization ID cannot be verified as audit or investigation scope.",
            )
        return "organization"

    if scope_type == "organization":
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")

    audit = db.query(Audit).filter(Audit.id == scope_id).first()
    if audit:
        if audit.organization_id != org_id:
            raise HTTPException(status_code=403, detail="Cross-organization access denied.")
        if scope_type == "investigation":
            raise HTTPException(
                status_code=400,
                detail="Audit ID cannot be verified as investigation scope.",
            )
        return "audit"

    inv = db.query(Investigation).filter(Investigation.id == scope_id).first()
    if inv:
        if inv.organization_id != org_id:
            raise HTTPException(status_code=403, detail="Cross-organization access denied.")
        if scope_type == "audit":
            raise HTTPException(
                status_code=400,
                detail="Investigation ID cannot be verified as audit scope.",
            )
        return "investigation"

    org = db.query(Organization).filter(Organization.id == scope_id).first()
    if org or scope_id.startswith("ORG-"):
        if scope_id != org_id:
            raise HTTPException(status_code=403, detail="Cross-organization access denied.")
        if scope_type in ("audit", "investigation"):
            raise HTTPException(
                status_code=400,
                detail="Organization ID cannot be verified as audit or investigation scope.",
            )
        return "organization"

    if scope_type in ("audit", "investigation"):
        return scope_type
    return "investigation" if scope_id.startswith("INV-") else "audit"


@router.post("/api/integrity/verify")
def verify_integrity_chain(
    payload: IntegrityVerifyIn,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    resolved_type = _verify_scope_belongs_to_org(db, payload.scope_id, ctx.organization_id, payload.scope_type)
    return integrity_service.verify_chain(db, payload.scope_id, scope_type=resolved_type)


def _checkpoint_operational_response(cp: IntegrityCheckpoint, *, local_valid: bool) -> dict:
    ext_anchored, ts_verified, worm_verified = integrity_service._verify_external_anchor(cp)
    return {
        "checkpoint_id": cp.id,
        "scope_type": cp.scope_type,
        "scope_id": cp.scope_id,
        "checkpoint_seq": cp.checkpoint_seq,
        "prev_checkpoint_hash": cp.prev_checkpoint_hash,
        "event_count": cp.event_count,
        "head_hash": cp.head_hash,
        "manifest_hash": cp.manifest_hash,
        "signing_key_id": cp.signing_key_id,
        "anchor_provider": cp.anchor_provider,
        "anchor_mode": settings.ANCHOR_MODE,
        "anchor_status": cp.anchor_status,
        "attempt_count": int(cp.attempt_count or 0),
        "last_error": cp.last_error,
        "local_checkpoint_valid": local_valid,
        "externally_anchored": ext_anchored,
        "checkpoint_anchored": ext_anchored,
        "trusted_timestamp_verified": ts_verified,
        "immutable_storage_verified": worm_verified,
        "anchor_uri": cp.anchor_uri,
        "created_at": cp.created_at,
        "anchored_at": cp.anchored_at,
    }


@router.get("/api/integrity/checkpoints/{checkpoint_id}")
def get_checkpoint_anchor_status(
    checkpoint_id: str,
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    cp = db.query(IntegrityCheckpoint).filter(IntegrityCheckpoint.id == checkpoint_id).first()
    if cp is None:
        raise HTTPException(status_code=404, detail="Checkpoint not found.")
    owning_org = resolve_checkpoint_organization_id(db, cp)
    if owning_org != ctx.organization_id:
        raise HTTPException(status_code=403, detail="Cross-organization access denied.")
    local_valid = (
        verify_checkpoint_hmac(cp)
        if cp.manifest_hash is None
        else (verify_manifest_integrity(cp) and verify_checkpoint_hmac(cp))
    )
    return _checkpoint_operational_response(cp, local_valid=local_valid)


@router.post("/api/integrity/{scope_id}/checkpoint")
def anchor_integrity_checkpoint(
    scope_id: str,
    scope_type: Optional[str] = None,
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    resolved_type = _verify_scope_belongs_to_org(db, scope_id, ctx.organization_id, scope_type)
    cp = integrity_service.create_checkpoint(db, scope_id, scope_type=resolved_type)
    if not cp:
        raise HTTPException(status_code=400, detail="Cannot create checkpoint for unverified or empty chain.")

    if settings.ANCHOR_MODE != "disabled" and cp.anchor_status in ("pending", "failed"):
        async def _noop_async():
            return None

        task_queue_service.enqueue(
            db=db,
            organization_id=ctx.organization_id,
            resource_id=cp.id,
            task_type="external_checkpoint_anchor",
            coro_factory=_noop_async,
            idempotency_key=f"external_checkpoint_anchor:{cp.id}",
            dispatch_local=False,
            allow_retry_on_failed=True,
        )

    local_valid = (
        verify_checkpoint_hmac(cp)
        if cp.manifest_hash is None
        else (verify_manifest_integrity(cp) and verify_checkpoint_hmac(cp))
    )
    return _checkpoint_operational_response(cp, local_valid=local_valid)


# --- OBSERVABILITY, TASKS & BENCHMARKS ---


@router.get("/ready")
def readiness_check(db: Session = Depends(get_db)):
    try:
        try:
            db.execute(text("SELECT 1"))
        except (OperationalError, DBAPIError):
            db.rollback()
            db.invalidate()
            db.execute(text("SELECT 1"))
    except Exception as exc:
        orig = getattr(exc, "orig", None) or exc
        logger.warning(
            json.dumps(
                {
                    "event": "readiness_database_error",
                    "error_type": type(exc).__name__,
                    "orig_type": type(orig).__name__,
                    "pgcode": getattr(orig, "pgcode", None),
                    "reason": redact_sensitive_text(str(orig))[:240],
                }
            )
        )
        raise HTTPException(status_code=503, detail="Database unavailable")
    redis_info = task_queue_service.ping_redis()
    storage_info = storage_service.storage_health()
    if settings.REDIS_URL and not redis_info.get("connected"):
        raise HTTPException(status_code=503, detail="Redis unavailable")
    if (settings.STORAGE_BACKEND == "s3" or settings.ENVIRONMENT.lower() == "production") and storage_info.get("status") != "healthy":
        raise HTTPException(status_code=503, detail="S3 storage unavailable")
    return {
        "ready": True,
        "database": "ok",
        "database_dialect": db.bind.dialect.name if db.bind else "unknown",
        "redis": redis_info.get("status"),
        "storage": storage_info.get("status"),
    }


@router.get("/metrics")
def system_metrics(
    ctx: AuthContext = Depends(require_permission("view_monitoring")),
    db: Session = Depends(get_db),
):
    from app.core.llm_provider import llm_provider
    from app.models.maturity import InvestigationCostRecord

    snap = metrics_collector.snapshot()
    snap["worker"] = task_queue_service.worker_health(db)
    snap["storage"] = storage_service.storage_health()
    snap["storage_backend"] = settings.STORAGE_BACKEND
    snap["environment"] = settings.ENVIRONMENT
    provider, model_id = llm_provider.resolve_active_provider()
    snap["ai_provider"] = {
        "active_provider": provider,
        "active_model": model_id,
        "ai_available": llm_provider.is_ai_available,
        "recent_telemetry": llm_provider.get_recent_telemetry()[-10:],
    }
    cost_rows = (
        db.query(InvestigationCostRecord)
        .filter(InvestigationCostRecord.organization_id == ctx.organization_id)
        .all()
    )
    snap["token_consumption"] = sum(r.input_tokens + r.output_tokens for r in cost_rows)
    snap["estimated_cost_usd"] = round(sum(r.estimated_cost_usd for r in cost_rows), 6)
    return snap


@router.post("/api/ops/tasks/recover")
def recover_stale_background_tasks(
    ctx: AuthContext = Depends(require_permission("manage_org")),
    db: Session = Depends(get_db),
):
    return task_queue_service.recover_stale_tasks(db)


@router.get("/api/tasks")
def list_background_tasks(
    ctx: AuthContext = Depends(require_permission("view_results")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(BackgroundTaskRecord)
        .filter(BackgroundTaskRecord.organization_id == ctx.organization_id)
        .order_by(BackgroundTaskRecord.created_at.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": r.id,
            "resource_id": r.resource_id,
            "task_type": r.task_type,
            "status": r.status,
            "retry_count": r.retry_count,
            "progress_pct": r.progress_pct,
            "error_details": r.error_details,
            "created_at": r.created_at,
            "completed_at": r.completed_at,
        }
        for r in rows
    ]


@router.post("/api/benchmarks/run")
async def run_evaluation_benchmark(ctx: AuthContext = Depends(require_permission("view_results"))):
    return await benchmark_service.run_benchmark()
