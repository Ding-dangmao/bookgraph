"""TOPC bridge API — catalog, overview, knowledge-pack, book-scoped retrieve."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.database import get_db
from backend.core.response import fail, ok
from backend.schemas.bridge import (
    BridgeRetrieveIn,
    KnowledgeCoverageIn,
    KnowledgePackIn,
    PrerequisiteAnalysisIn,
    ResolveSkillsIn,
)
from backend.schemas.explore import ExploreIn, ExploreOptions
from backend.services.bridge_catalog import get_bridge_overview, list_bridge_catalog
from backend.services.bridge_knowledge import (
    knowledge_coverage,
    prerequisite_analysis,
    resolve_skills,
)
from backend.services.bridge_pack import build_knowledge_pack
from backend.services.bridge_toc import get_bridge_toc
from backend.services.code_preserve import collect_code_snippets
from backend.services.document import DocumentNotFoundError, get_active_book
from backend.services.explore import explore

router = APIRouter(prefix="/bridge", tags=["bridge"])

# Fields the tutorial pipeline actually reads from a figure record. Everything
# else (raw vision context, OCR, embedding bookkeeping) only bloats the payload.
_FIGURE_KEEP_FIELDS = (
    "block_id",
    "chapter_id",
    "page_number",
    "caption",
    "figure_id",
    "figure_name",
    "figure_title",
    "image_url",
    "content",
    "order_index",
    "vision_summary",
    "teaching_point",
    "object_identity",
    "vision_keywords",
    "suitable_contexts",
    "placement_hint",
    "prerequisite_concepts",
    "vision_confidence",
    "fig_type",
)


def _compact_figure(img: dict) -> dict:
    """Project a figure record down to the fields tutorial prompts consume."""
    out = {key: img[key] for key in _FIGURE_KEEP_FIELDS if key in img}
    vision = img.get("vision") if isinstance(img.get("vision"), dict) else None
    if vision:
        confidence = vision.get("confidence")
        if out.get("vision_confidence") is None and confidence is not None:
            out["vision_confidence"] = confidence
        if out.get("fig_type") is None and vision.get("fig_type") is not None:
            out["fig_type"] = vision["fig_type"]
    return out


def require_bridge_key(
    x_bridge_key: str | None = Header(default=None, alias="X-Bridge-Key"),
) -> None:
    settings = get_settings()
    expected = (settings.bridge_api_key or "").strip()
    if not expected:
        return
    if not x_bridge_key or x_bridge_key.strip() != expected:
        raise HTTPException(status_code=401, detail="invalid bridge key")


@router.get("/catalog")
def bridge_catalog(
    db: Session = Depends(get_db),
    _: None = Depends(require_bridge_key),
):
    try:
        out = list_bridge_catalog(db)
        return ok(out.model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(str(exc), code=500))


@router.get("/books/{book_id}/overview")
def bridge_overview(
    book_id: UUID,
    top_n: int = Query(24, ge=5, le=80),
    db: Session = Depends(get_db),
    _: None = Depends(require_bridge_key),
):
    try:
        out = get_bridge_overview(db, book_id, top_n=top_n)
        return ok(out.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(str(exc), code=500))


@router.get("/books/{book_id}/toc")
def bridge_toc(
    book_id: UUID,
    db: Session = Depends(get_db),
    _: None = Depends(require_bridge_key),
):
    try:
        out = get_bridge_toc(db, book_id)
        return ok(out.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(str(exc), code=500))


@router.post("/books/{book_id}/knowledge-pack")
def bridge_knowledge_pack(
    book_id: UUID,
    body: KnowledgePackIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_bridge_key),
):
    try:
        out = build_knowledge_pack(db, book_id, body)
        return ok(out.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(str(exc), code=500))


@router.post("/books/{book_id}/retrieve")
def bridge_retrieve(
    book_id: UUID,
    body: BridgeRetrieveIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_bridge_key),
):
    try:
        book = get_active_book(db, book_id)
        payload = ExploreIn(
            query=body.query,
            book_ids=[book_id],
            options=ExploreOptions(
                include_graph=body.include_graph,
                include_evidence=body.include_evidence,
                expand_relations=body.expand_relations,
                max_nodes=body.max_nodes,
                # Callers of this bridge only consume the structured grounding
                # and the standalone figure catalog, so skip the embedding image
                # search (its results are overwritten below) and the extra LLM
                # compose pass unless explicitly requested.
                include_images=False,
                compose_with_llm=body.compose_with_llm,
                image_limit=body.image_limit,
            ),
        )
        out = explore(db, payload)
        data = out.model_dump(mode="json")
        data["book_id"] = str(book_id)
        data["title"] = book.title
        if body.include_code_snippets:
            near_ids = [
                ev.block_id
                for ev in (out.evidence or [])
                if getattr(ev, "block_id", None)
            ]
            snippets = collect_code_snippets(
                db,
                book_id,
                chapter_ids=list(body.chapter_ids) if body.chapter_ids else None,
                near_block_ids=near_ids or None,
                max_snippets=12,
                max_total_chars=4000,
            )
            data["code_snippets"] = [
                {
                    "block_id": str(s["block_id"]),
                    "chapter_id": str(s["chapter_id"]) if s.get("chapter_id") else None,
                    "page_number": s.get("page_number"),
                    "language": s.get("language"),
                    "content": s["content"],
                    "order_index": s.get("order_index") or 0,
                    "promoted": s.get("promoted"),
                }
                for s in snippets
            ]
        else:
            data["code_snippets"] = []

        if body.include_images and body.images_max > 0:
            from backend.services.book_images import figures_for_tutorial

            data["images"] = [
                _compact_figure(img)
                for img in figures_for_tutorial(
                    db,
                    book_id,
                    chapter_ids=list(body.chapter_ids) if body.chapter_ids else None,
                    max_images=body.images_max,
                    require_understood=True,
                    resolve_storage=False,
                )
                if isinstance(img, dict)
            ]
        else:
            data["images"] = []
        return ok(data)
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(str(exc), code=500))


@router.post("/knowledge/resolve-skills")
def bridge_resolve_skills(
    body: ResolveSkillsIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_bridge_key),
):
    try:
        out = resolve_skills(
            db,
            body.skills,
            book_id=body.book_id,
            limit_per_skill=body.limit_per_skill,
        )
        return ok(out)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(str(exc), code=500))


@router.post("/knowledge/prerequisite-analysis")
def bridge_prerequisite_analysis(
    body: PrerequisiteAnalysisIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_bridge_key),
):
    try:
        out = prerequisite_analysis(db, body.entity_ids, max_depth=body.max_depth)
        return ok(out)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(str(exc), code=500))


@router.post("/knowledge/knowledge-coverage")
def bridge_knowledge_coverage(
    body: KnowledgeCoverageIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_bridge_key),
):
    try:
        out = knowledge_coverage(db, body.skills, book_id=body.book_id)
        return ok(out)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(str(exc), code=500))
