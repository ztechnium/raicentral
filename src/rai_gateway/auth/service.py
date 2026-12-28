"""SaaS authentication service — sessions, login, logout, /me."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rai_gateway.auth.domain import SessionTokens
from rai_gateway.auth.passwords import verify_and_upgrade
from rai_gateway.auth.tokens import (
    create_user_access_token,
    generate_refresh_token,
    hash_token,
)
from rai_gateway.core.config import settings
from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.core.observability import generate_trace_id, log_siem_event
from rai_gateway.governance.domain import MembershipStatus
from rai_gateway.models.auth import AuthSession
from rai_gateway.models.database import AdminCredential, UserAccount, UserRole
from rai_gateway.models.governance import OrganizationMembership
from rai_gateway.models.productization import OrganizationOnboarding

# ``last_used_at`` is informational; it is stored at this resolution.
LAST_USED_RESOLUTION = timedelta(seconds=60)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _platform_roles(db: Session, user_id: str) -> tuple[str, ...]:
    rows = db.query(UserRole).filter(UserRole.user_id == user_id).all()
    return tuple(sorted({row.role_id for row in rows}))


def create_session(
    db: Session,
    *,
    user: UserAccount,
    authentication_assurance: str | None = "password",
    acr: str | None = None,
    amr: tuple[str, ...] = ("pwd",),
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> SessionTokens:
    now = _utcnow()
    refresh_raw = generate_refresh_token()
    session = AuthSession(
        user_id=user.user_id,
        refresh_token_hash=hash_token(refresh_raw),
        expires_at=now + timedelta(days=settings.auth_refresh_token_days),
        last_used_at=now,
        authentication_assurance=authentication_assurance,
        acr=acr,
        amr=",".join(amr) if amr else None,
        ip_hash=hash_token(ip_address) if ip_address else None,
        user_agent=(user_agent or "")[:512] or None,
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    platform_roles = _platform_roles(db, user.user_id)
    access = create_user_access_token(
        email=user.email,
        user_id=user.user_id,
        session_id=session.id,
        platform_roles=platform_roles,
        authentication_assurance=authentication_assurance,
        acr=acr,
        amr=list(amr),
        auth_time=int(now.timestamp()),
    )
    return SessionTokens(
        access_token=access,
        refresh_token=refresh_raw,
        session_id=session.id,
        expires_at=session.expires_at,
    )


def _apply_oidc_claim_mapping(
    db: Session,
    *,
    user: UserAccount,
    groups: list[str],
    department_name: str | None,
) -> dict[str, Any]:
    """Optionally sync membership roles/department from IdP claims (RAI-WP53)."""
    from rai_gateway.identity.federation import (
        map_groups_to_roles,
        parse_claim_role_map,
    )
    from rai_gateway.models.governance import Department

    summary: dict[str, Any] = {
        "applied": False,
        "mapped_roles": [],
        "department_id": None,
        "memberships_created": 0,
    }
    if not settings.oidc_apply_claim_mapping:
        return summary

    try:
        role_map = parse_claim_role_map(settings.admin_oidc_claim_role_map)
    except ValueError as exc:
        raise RaiException(
            error_code=ErrorCode.INVALID_REQUEST,
            message=f"Invalid OIDC claim role map: {exc}",
        ) from exc

    mapped_roles = map_groups_to_roles(groups, role_map=role_map)
    summary["mapped_roles"] = mapped_roles

    department_id = None
    if department_name:
        dept = db.query(Department).filter(Department.name == department_name).first()
        if dept is not None:
            department_id = dept.id
            summary["department_id"] = str(dept.id)

    created = 0
    for role in mapped_roles:
        existing = (
            db.query(OrganizationMembership)
            .filter(
                OrganizationMembership.user_id == user.user_id,
                OrganizationMembership.role == role,
                OrganizationMembership.status == MembershipStatus.ACTIVE.value,
            )
            .first()
        )
        if existing is None:
            db.add(
                OrganizationMembership(
                    user_id=user.user_id,
                    role=role,
                    status=MembershipStatus.ACTIVE.value,
                    department_id=department_id,
                    created_by="oidc-federation",
                )
            )
            created += 1
        elif department_id is not None and existing.department_id != department_id:
            existing.department_id = department_id

    if created or department_id is not None:
        db.commit()
    summary["applied"] = True
    summary["memberships_created"] = created
    return summary


def login_with_oidc(
    db: Session,
    *,
    id_token: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    """Product-user login via verified IdP OIDC ID token (fail-closed).

    Does not auto-provision users. Unknown emails are denied.
    """
    from rai_gateway.core.admin_oidc import AdminOidcVerifier
    from rai_gateway.identity.federation import (
        extract_department_claim,
        extract_group_claims,
    )

    claims = AdminOidcVerifier().verify_id_token(id_token)
    # Re-decode is unnecessary; extract groups from a second verify path via
    # unverified claims would be unsafe — use jwt get_unverified only after
    # signature success. Re-verify returns claims object without raw dict, so
    # extract groups by decoding header/payload only after verify succeeded.
    import jwt as pyjwt

    raw_claims = pyjwt.decode(id_token, options={"verify_signature": False})
    groups = extract_group_claims(
        raw_claims, groups_claim=settings.admin_oidc_groups_claim
    )
    department_name = extract_department_claim(
        raw_claims, department_claim=settings.admin_oidc_department_claim
    )

    user = (
        db.query(UserAccount).filter(UserAccount.email == claims.email.lower()).first()
    )
    if user is None or user.status != "active":
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="OIDC user is not provisioned for this instance",
        )

    mapping = _apply_oidc_claim_mapping(
        db,
        user=user,
        groups=groups,
        department_name=department_name,
    )

    assurance = claims.authentication_assurance or "oidc"
    tokens = create_session(
        db,
        user=user,
        authentication_assurance=assurance,
        acr=claims.acr,
        amr=claims.amr or ("oidc",),
        ip_address=ip_address,
        user_agent=user_agent,
    )
    log_siem_event(
        trace_id=generate_trace_id(),
        event_type="auth.oidc_login",
        decision="allow",
        metadata={
            "user_id": user.user_id,
            "email": user.email,
            "idp_issuer": claims.issuer,
            "mapped_roles": mapping.get("mapped_roles") or [],
        },
    )
    body = _session_response(db, user, tokens)
    body["federation"] = {
        "idp_subject": claims.subject,
        "idp_issuer": claims.issuer,
        "groups": groups,
        "claim_mapping": mapping,
    }
    return body


def _create_bootstrap_admin(db: Session, email: str) -> AdminCredential | None:
    """First sign-in on a new database, whichever login endpoint it uses.

    Creates nothing unless the bootstrap admin is enabled (it is off in production).
    """
    from rai_gateway.services.admin_console import _ensure_bootstrap_admin

    try:
        _ensure_bootstrap_admin(db)
    except IntegrityError:  # another request created it at the same moment
        db.rollback()
    return db.query(AdminCredential).filter(AdminCredential.email == email).first()


def login_with_password(
    db: Session,
    *,
    email: str,
    password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    normalized = email.strip().lower()
    credential = (
        db.query(AdminCredential).filter(AdminCredential.email == normalized).first()
    )
    if credential is None and normalized == (
        settings.admin_bootstrap_email.strip().lower()
    ):
        credential = _create_bootstrap_admin(db, normalized)
    if not credential or not credential.is_active:
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="Invalid email or password",
        )

    user = (
        db.query(UserAccount).filter(UserAccount.user_id == credential.user_id).first()
    )
    if not user or user.status != "active":
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="Invalid email or password",
        )

    ok, upgraded = verify_and_upgrade(password, credential.password_hash)
    if not ok:
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="Invalid email or password",
        )
    if upgraded:
        credential.password_hash = upgraded
        db.commit()

    tokens = create_session(
        db,
        user=user,
        authentication_assurance="password",
        amr=("pwd",),
        ip_address=ip_address,
        user_agent=user_agent,
    )
    log_siem_event(
        trace_id=generate_trace_id(),
        event_type="auth.login",
        decision="allow",
        metadata={"user_id": user.user_id, "email": user.email},
    )
    return _session_response(db, user, tokens)


def refresh_session(
    db: Session,
    *,
    refresh_token: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    token_hash = hash_token(refresh_token)
    session = (
        db.query(AuthSession)
        .filter(AuthSession.refresh_token_hash == token_hash)
        .first()
    )
    now = _utcnow()
    if session is None:
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="Invalid refresh token",
        )

    if session.revoked_at is not None:
        # Refresh-token reuse after rotation/revocation — revoke the family.
        _revoke_user_sessions(db, session.user_id)
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="Refresh token reuse detected",
        )

    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        session.revoked_at = now
        db.commit()
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="Refresh token expired",
        )

    user = db.query(UserAccount).filter(UserAccount.user_id == session.user_id).first()
    if not user or user.status != "active":
        session.revoked_at = now
        db.commit()
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="User is not active",
        )

    # Rotate: revoke current, issue new session linked to previous.
    session.revoked_at = now
    amr = tuple(p for p in (session.amr or "").split(",") if p)
    tokens = create_session(
        db,
        user=user,
        authentication_assurance=session.authentication_assurance,
        acr=session.acr,
        amr=amr or ("pwd",),
        ip_address=ip_address,
        user_agent=user_agent,
    )
    # Link rotation chain
    new_session = (
        db.query(AuthSession).filter(AuthSession.id == tokens.session_id).one()
    )
    new_session.rotated_from_id = session.id
    db.commit()

    return _session_response(db, user, tokens)


def logout_session(db: Session, *, session_id: UUID | str | None) -> None:
    if not session_id:
        return
    sid = UUID(str(session_id))
    session = db.query(AuthSession).filter(AuthSession.id == sid).first()
    if session and session.revoked_at is None:
        session.revoked_at = _utcnow()
        db.commit()
        log_siem_event(
            trace_id=generate_trace_id(),
            event_type="auth.logout",
            decision="allow",
            metadata={"user_id": session.user_id, "session_id": str(session.id)},
        )


def logout_all_sessions(db: Session, *, user_id: str) -> int:
    count = _revoke_user_sessions(db, user_id)
    log_siem_event(
        trace_id=generate_trace_id(),
        event_type="auth.logout_all",
        decision="allow",
        metadata={"user_id": user_id, "revoked": count},
    )
    return count


def _revoke_user_sessions(db: Session, user_id: str) -> int:
    now = _utcnow()
    sessions = (
        db.query(AuthSession)
        .filter(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .all()
    )
    for session in sessions:
        session.revoked_at = now
    db.commit()
    return len(sessions)


def require_active_session(db: Session, session_id: str | None, user_id: str) -> None:
    """Reject revoked/expired sessions even if the access JWT is still valid."""
    if not session_id:
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="Session required",
        )
    session = (
        db.query(AuthSession).filter(AuthSession.id == UUID(str(session_id))).first()
    )
    if session is None or session.user_id != user_id or session.revoked_at is not None:
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="Session is not active",
        )
    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= _utcnow():
        raise RaiException(
            error_code=ErrorCode.UNAUTHENTICATED,
            message="Session expired",
        )
    last_used_at = session.last_used_at
    if last_used_at is not None and last_used_at.tzinfo is None:
        last_used_at = last_used_at.replace(tzinfo=timezone.utc)
    now = _utcnow()
    # Writing on every request costs a commit and makes parallel requests of the same
    # session wait for each other's row lock.
    if last_used_at is None or now - last_used_at >= LAST_USED_RESOLUTION:
        session.last_used_at = now
        db.commit()


def build_me_response(db: Session, user: UserAccount) -> dict[str, Any]:
    platform_roles = list(_platform_roles(db, user.user_id))
    memberships = (
        db.query(OrganizationMembership)
        .filter(
            OrganizationMembership.user_id == user.user_id,
            OrganizationMembership.status == MembershipStatus.ACTIVE.value,
        )
        .all()
    )
    welcome = (
        db.query(OrganizationOnboarding)
        .filter(OrganizationOnboarding.singleton_key == "default")
        .first()
    )
    roles = sorted({m.role for m in memberships})
    return {
        "user": {
            "id": user.user_id,
            "email": user.email,
            "name": user.name,
            "email_verified": user.email_verified_at is not None,
        },
        "session": {
            "authentication_assurance": None,
            "acr": None,
            "amr": [],
        },
        "roles": roles,
        "memberships": [{"id": str(m.id), "role": m.role} for m in memberships],
        "welcome_completed": (
            welcome.welcome_completed_at is not None if welcome is not None else False
        ),
        "platform_roles": platform_roles,
    }


def _session_response(
    db: Session, user: UserAccount, tokens: SessionTokens
) -> dict[str, Any]:
    me = build_me_response(db, user)
    return {
        "access_token": tokens.access_token,
        "refresh_token": tokens.refresh_token,
        "token_type": tokens.token_type,
        "session_id": str(tokens.session_id),
        "expires_at": tokens.expires_at.isoformat(),
        **me,
    }
