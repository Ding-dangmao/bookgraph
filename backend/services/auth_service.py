"""Local session after TOPC unified-account password verify; keep extension attrs locally."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.models.user import AppUser, AuthSession
from backend.services import topc_account_client


def _hash_token(plain: str) -> str:
    return hashlib.sha256(plain.encode("utf-8")).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def user_to_dict(user: AppUser) -> dict:
    return {
        "id": str(user.id),
        "username": user.username,
        "display_name": user.display_name,
        "email": user.email,
        "external_source": user.external_source,
        "external_source_id": user.external_source_id,
        "oj_role_id": user.oj_role_id,
        "status": user.status,
        "bio": user.bio,
        "timezone": user.timezone,
        "learning_style": user.learning_style,
        "preferred_pace": user.preferred_pace,
        "content_complexity": user.content_complexity,
        "learning_goals": user.learning_goals,
        "preferred_formats": user.preferred_formats or [],
        "notification_prefs": user.notification_prefs or {},
        "extra_attrs": user.extra_attrs or {},
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }


def login(db: Session, username: str, password: str) -> dict:
    """Verify via TOPC account API, upsert local user, issue opaque session token."""
    username = username.strip()
    existing = (
        db.query(AppUser)
        .filter(AppUser.username == username, AppUser.status != "deleted")
        .one_or_none()
    )
    expected_source_id = existing.external_source_id if existing else None

    account = topc_account_client.verify_password(
        username,
        password,
        expected_source_id=expected_source_id,
    )

    user = (
        db.query(AppUser)
        .filter(
            AppUser.external_source == account.source,
            AppUser.external_source_id == account.source_id,
        )
        .one_or_none()
    )

    if user is None:
        conflict = (
            db.query(AppUser)
            .filter(AppUser.username == account.username)
            .one_or_none()
        )
        if conflict is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="发现尚未绑定的同名本地账号，请先完成账户身份核验",
            )
        user = AppUser(
            id=uuid.uuid4(),
            username=account.username,
            display_name=account.display_name or account.username,
            email=account.email,
            external_source=account.source,
            external_source_id=account.source_id,
            oj_role_id=account.oj_role_id,
            status="active",
            preferred_formats=[],
            notification_prefs={},
            extra_attrs={},
        )
        db.add(user)
    else:
        if user.status not in ("active", "pending"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="本系统账号已停用",
            )
        # Sync mirror fields from account API; never wipe local extensions
        user.username = account.username
        user.display_name = account.display_name or user.display_name
        user.email = account.email
        user.oj_role_id = account.oj_role_id
        user.status = "active"

    user.last_login_at = _utcnow()

    settings = get_settings()
    plain = secrets.token_urlsafe(32)
    session = AuthSession(
        id=uuid.uuid4(),
        user_id=user.id,
        token_hash=_hash_token(plain),
        expires_at=_utcnow() + timedelta(hours=settings.auth_session_hours),
        created_at=_utcnow(),
    )
    db.add(session)
    db.commit()
    db.refresh(user)

    return {
        "access_token": plain,
        "token_type": "Bearer",
        "expires_in": settings.auth_session_hours * 3600,
        "user": user_to_dict(user),
    }


def get_user_by_token(db: Session, plain_token: str) -> AppUser | None:
    if not plain_token:
        return None
    row = (
        db.query(AuthSession)
        .filter(
            AuthSession.token_hash == _hash_token(plain_token),
            AuthSession.revoked_at.is_(None),
        )
        .one_or_none()
    )
    if row is None:
        return None
    exp = row.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp < _utcnow():
        return None
    user = db.get(AppUser, row.user_id)
    if user is None or user.status != "active":
        return None
    return user


def logout(db: Session, plain_token: str) -> None:
    row = (
        db.query(AuthSession)
        .filter(AuthSession.token_hash == _hash_token(plain_token))
        .one_or_none()
    )
    if row and row.revoked_at is None:
        row.revoked_at = _utcnow()
        db.commit()


def update_extensions(db: Session, user: AppUser, patch: dict) -> AppUser:
    """Update BookGraph-only extension fields; never touch password or account API."""
    allowed = {
        "display_name",
        "bio",
        "timezone",
        "learning_style",
        "preferred_pace",
        "content_complexity",
        "learning_goals",
        "preferred_formats",
        "notification_prefs",
        "extra_attrs",
    }
    for key, value in patch.items():
        if key in allowed and value is not None:
            setattr(user, key, value)
    db.commit()
    db.refresh(user)
    return user
