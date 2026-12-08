"""Auth endpoints: TOPC unified account verify + local session / extensions."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from backend.api.deps_auth import get_current_user
from backend.core.database import get_db
from backend.core.response import ok
from backend.models.user import AppUser
from backend.schemas.auth import LoginIn, ProfilePatchIn
from backend.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)) -> dict:
    data = auth_service.login(db, body.username, body.password)
    return ok(data)


@router.post("/logout")
def logout(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict:
    if authorization and authorization.lower().startswith("bearer "):
        auth_service.logout(db, authorization.split(" ", 1)[1].strip())
    return ok({"logged_out": True})


@router.get("/me")
def me(user: AppUser = Depends(get_current_user)) -> dict:
    return ok(auth_service.user_to_dict(user))


@router.patch("/me")
def patch_me(
    body: ProfilePatchIn,
    user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    patch = body.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="没有可更新字段",
        )
    # Re-load attached to this session
    db_user = db.get(AppUser, user.id)
    if db_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    updated = auth_service.update_extensions(db, db_user, patch)
    return ok(auth_service.user_to_dict(updated))
