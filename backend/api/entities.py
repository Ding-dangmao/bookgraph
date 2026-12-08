"""Entity detail and review APIs."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.enums import ReviewStatus
from backend.core.response import fail, ok
from backend.schemas.graph import ReviewPatchIn
from backend.services.graph_query import (
    EntityNotFoundError,
    LearningDependencyNotFoundError,
    get_entity_detail,
    patch_entity_review,
    patch_learning_dependency_review,
)

router = APIRouter(tags=["entities"])

_VALID_REVIEW = {s.value for s in ReviewStatus}


@router.get("/entities/{entity_id}")
def entity_detail(entity_id: UUID, db: Session = Depends(get_db)):
    try:
        detail = get_entity_detail(db, entity_id)
        return ok(detail.model_dump(mode="json"))
    except EntityNotFoundError:
        return JSONResponse(status_code=404, content=fail("实体不存在", code=404))


@router.patch("/entities/{entity_id}/review")
def entity_review(entity_id: UUID, body: ReviewPatchIn, db: Session = Depends(get_db)):
    if body.review_status not in _VALID_REVIEW:
        return JSONResponse(
            status_code=400,
            content=fail("review_status 必须是 pending|verified|rejected", code=400),
        )
    try:
        out = patch_entity_review(db, entity_id, body.review_status)
        db.commit()
        return ok(out.model_dump(mode="json"))
    except EntityNotFoundError:
        return JSONResponse(status_code=404, content=fail("实体不存在", code=404))


@router.patch("/learning-dependencies/{dep_id}/review")
def learning_dependency_review(
    dep_id: UUID, body: ReviewPatchIn, db: Session = Depends(get_db)
):
    if body.review_status not in _VALID_REVIEW:
        return JSONResponse(
            status_code=400,
            content=fail("review_status 必须是 pending|verified|rejected", code=400),
        )
    try:
        out = patch_learning_dependency_review(db, dep_id, body.review_status)
        db.commit()
        return ok(out.model_dump(mode="json"))
    except LearningDependencyNotFoundError:
        return JSONResponse(status_code=404, content=fail("学习依赖不存在", code=404))
