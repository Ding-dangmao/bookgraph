"""Thin hybrid search endpoint (same retrieval core as explore)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.response import fail, ok
from backend.services.graph_query import _entity_out
from backend.services.image_search import search_images
from backend.services.knowledge_search import search_knowledge

router = APIRouter(tags=["search"])


class HybridSearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    book_ids: list[UUID] = Field(default_factory=list)
    expand_relations: bool = True
    max_nodes: int = Field(default=40, ge=5, le=100)


class ImageSearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    book_ids: list[UUID] = Field(default_factory=list)
    limit: int = Field(default=24, ge=1, le=100)
    context: list[str] = Field(
        default_factory=list,
        description="Optional context phrases (entity names, chapter hints) used to split/embed",
    )
    split_query: bool = Field(
        default=True,
        description="Split user utterance into sub-queries before hybrid image search",
    )


@router.post("/search/hybrid")
def post_hybrid_search(body: HybridSearchIn, db: Session = Depends(get_db)):
    q = (body.query or "").strip()
    if not q:
        return JSONResponse(status_code=400, content=fail("query 不能为空", code=400))
    try:
        result = search_knowledge(
            db,
            q,
            book_ids=list(body.book_ids) or None,
            expand=body.expand_relations,
            max_nodes=body.max_nodes,
            include_evidence=False,
        )
        items = []
        hit_map = {h.entity_id: h for h in result.hits}
        for eid in result.seed_ids:
            ent = result.entities.get(eid)
            if not ent:
                continue
            hit = hit_map.get(eid)
            items.append(
                {
                    "entity": _entity_out(ent).model_dump(mode="json"),
                    "score": hit.score if hit else 0.0,
                    "match_reasons": hit.reasons if hit else [],
                }
            )
        return ok(
            {
                "query": q,
                "modes": result.modes,
                "items": items,
                "total": len(items),
                "expanded_nodes": len(result.entity_ids),
            }
        )
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=500,
            content=fail(f"hybrid search failed: {exc}", code=500),
        )


@router.post("/search/images")
def post_image_search(body: ImageSearchIn, db: Session = Depends(get_db)):
    """词义搜图：按 caption / vision 摘要做向量+关键词混合检索 IMAGE 块。"""
    q = (body.query or "").strip()
    if not q:
        return JSONResponse(status_code=400, content=fail("query 不能为空", code=400))
    try:
        result = search_images(
            db,
            q,
            book_ids=list(body.book_ids) or None,
            limit=body.limit,
            context=list(body.context) or None,
            split_query=bool(body.split_query),
        )
        return ok(result)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=500,
            content=fail(f"image search failed: {exc}", code=500),
        )
