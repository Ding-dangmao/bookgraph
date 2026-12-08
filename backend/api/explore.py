"""POST /api/explore — real knowledge retrieval for Explorer."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.response import fail, ok
from backend.schemas.explore import ExploreIn
from backend.services.explore import explore

router = APIRouter(tags=["explore"])


@router.post("/explore")
def post_explore(body: ExploreIn, db: Session = Depends(get_db)):
    query = (body.query or "").strip()
    if not query:
        return JSONResponse(status_code=400, content=fail("query 不能为空", code=400))
    try:
        out = explore(db, body)
        return ok(out.model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=500,
            content=fail(f"探索检索失败: {exc}", code=500),
        )
