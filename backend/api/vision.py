"""Vision backlog / queue inspection APIs for BookGraph FE ops."""

from __future__ import annotations

import logging
import os
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.database import get_db
from backend.core.response import fail, ok
from backend.services.chapter_gate import (
    chapter_split_confirmed_sql,
    is_chapter_split_confirmed,
)
from backend.services.images_gate import (
    images_extract_confirmed_sql,
    is_images_extract_confirmed,
)
from backend.services.parse import get_active_book, ParseNotFoundError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/vision", tags=["vision"])


def _broker_url() -> str:
    settings = get_settings()
    return (
        getattr(settings, "celery_broker_url", None)
        or os.environ.get("CELERY_BROKER_URL")
        or getattr(settings, "redis_url", None)
        or os.environ.get("REDIS_URL")
        or ""
    )


def _vision_queue_depth() -> int | None:
    try:
        import redis

        url = _broker_url()
        if not url:
            return None
        return int(redis.from_url(url).llen("vision") or 0)
    except Exception as exc:  # noqa: BLE001
        logger.warning("vision queue depth unavailable: %s", exc)
        return None


def _parse_vision_queue_jobs(limit: int = 50) -> list[dict[str, Any]]:
    """Peek Celery vision queue messages and extract book/block/tier."""
    import base64
    import json

    try:
        import redis
    except Exception:
        return []

    url = _broker_url()
    if not url:
        return []
    try:
        r = redis.from_url(url)
        raw_items = r.lrange("vision", 0, max(0, limit - 1)) or []
    except Exception as exc:  # noqa: BLE001
        logger.warning("peek vision queue failed: %s", exc)
        return []

    out: list[dict[str, Any]] = []
    for raw in raw_items:
        try:
            msg = json.loads(raw)
            headers = msg.get("headers") or {}
            task = str(headers.get("task") or "")
            argsrepr = str(headers.get("argsrepr") or "")
            body_b64 = msg.get("body") or ""
            args: list[Any] = []
            if body_b64:
                try:
                    decoded = json.loads(base64.b64decode(body_b64).decode("utf-8"))
                    # Celery body: [args, kwargs, embed]
                    if isinstance(decoded, list) and decoded:
                        maybe_args = decoded[0]
                        if isinstance(maybe_args, list):
                            args = maybe_args
                except Exception:  # noqa: BLE001
                    args = []
            book_id = str(args[0]) if len(args) >= 1 else ""
            tier = "batch"
            block_id = ""
            if "annotate_image_block" in task:
                block_id = str(args[1]) if len(args) >= 2 else ""
                tier = str(args[2]) if len(args) >= 3 else "batch"
            elif "annotate_book_images" in task:
                tier = str(args[1]) if len(args) >= 2 else "batch"
            else:
                # fallback parse argsrepr
                if "'complex'" in argsrepr or '"complex"' in argsrepr:
                    tier = "complex"
            out.append(
                {
                    "celery_task_id": headers.get("id"),
                    "task": task.split(".")[-1] if task else "",
                    "book_id": book_id,
                    "block_id": block_id or None,
                    "tier": "complex" if tier == "complex" else "batch",
                    "model": (
                        get_settings().vision_complex_model
                        if tier == "complex"
                        else get_settings().vision_batch_model
                    ),
                }
            )
        except Exception:  # noqa: BLE001
            continue
    return out


@router.get("/missing")
def list_missing_vision_images(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """List IMAGE blocks that still need vision annotation (ops queue UI)."""
    try:
        total = int(
            db.execute(
                text(
                    """
                    SELECT count(*)
                    FROM document_blocks db
                    JOIN books b ON b.id = db.book_id
                    WHERE b.deleted_at IS NULL
                      AND """
                    + chapter_split_confirmed_sql("b")
                    + """
                      AND """
                    + images_extract_confirmed_sql("b")
                    + """
                      AND db.block_type = 'image'
                      AND coalesce(db.source_metadata->>'discarded','')
                          NOT IN ('true','True','1')
                      AND NOT (
                        db.source_metadata ? 'vision'
                        AND (
                          coalesce(db.source_metadata->'vision'->>'skipped','false')
                            IN ('true','True')
                          OR coalesce(db.source_metadata->'vision'->>'summary','') <> ''
                        )
                      )
                    """
                )
            ).scalar()
            or 0
        )
        rows = db.execute(
            text(
                """
                SELECT db.id AS block_id,
                       b.id AS book_id,
                       coalesce(b.title, '') AS book_title,
                       db.page_number,
                       db.chapter_id,
                       left(coalesce(db.source_metadata->>'caption_text', ''), 240)
                         AS caption,
                       coalesce(db.source_metadata->>'content_hash', '') AS content_hash,
                       coalesce(
                         (db.source_metadata->'vision_fail'->>'retry_count')::int,
                         0
                       ) AS retry_count,
                       left(
                         coalesce(db.source_metadata->'vision_fail'->>'last_error', ''),
                         300
                       ) AS last_error,
                       coalesce(db.source_metadata->'vision_fail'->>'last_tier', '')
                         AS last_tier,
                       coalesce(db.source_metadata->'vision_fail'->>'last_at', '')
                         AS last_fail_at
                FROM document_blocks db
                JOIN books b ON b.id = db.book_id
                WHERE b.deleted_at IS NULL
                  AND """
                + chapter_split_confirmed_sql("b")
                + """
                  AND """
                + images_extract_confirmed_sql("b")
                + """
                  AND db.block_type = 'image'
                  AND coalesce(db.source_metadata->>'discarded','')
                      NOT IN ('true','True','1')
                  AND NOT (
                    db.source_metadata ? 'vision'
                    AND (
                      coalesce(db.source_metadata->'vision'->>'skipped','false')
                        IN ('true','True')
                      OR coalesce(db.source_metadata->'vision'->>'summary','') <> ''
                    )
                  )
                ORDER BY
                  coalesce(
                    (db.source_metadata->'vision_fail'->>'retry_count')::int, 0
                  ) DESC,
                  b.title ASC,
                  db.page_number NULLS LAST,
                  db.order_index ASC
                LIMIT :lim OFFSET :off
                """
            ),
            {"lim": limit, "off": offset},
        ).mappings().all()

        queued_jobs = _parse_vision_queue_jobs(80)
        queued_by_block: dict[str, dict[str, Any]] = {}
        queued_books_batch: set[str] = set()
        queued_books_complex: set[str] = set()
        for job in queued_jobs:
            bid = str(job.get("book_id") or "")
            blid = str(job.get("block_id") or "")
            tier = str(job.get("tier") or "batch")
            if blid:
                queued_by_block[blid] = job
            elif bid:
                if tier == "complex":
                    queued_books_complex.add(bid)
                else:
                    queued_books_batch.add(bid)

        items: list[dict[str, Any]] = []
        for r in rows:
            bid = str(r["book_id"])
            blid = str(r["block_id"])
            qjob = queued_by_block.get(blid)
            queue_tier = None
            queue_task = None
            if qjob:
                queue_tier = qjob.get("tier")
                queue_task = qjob.get("task")
            elif bid in queued_books_complex:
                queue_tier = "complex"
                queue_task = "annotate_book_images"
            elif bid in queued_books_batch:
                queue_tier = "batch"
                queue_task = "annotate_book_images"
            items.append(
                {
                    "id": blid,
                    "block_id": blid,
                    "book_id": bid,
                    "book_title": r["book_title"] or "",
                    "page_number": r["page_number"],
                    "chapter_id": str(r["chapter_id"]) if r["chapter_id"] else None,
                    "caption": r["caption"] or "",
                    "content_hash": r["content_hash"] or "",
                    "image_url": f"/api/books/{bid}/images/{blid}",
                    "status": "queued" if queue_tier else "missing_vision",
                    "queue_tier": queue_tier,
                    "queue_task": queue_task,
                    "retry_count": int(r["retry_count"] or 0),
                    "last_error": r["last_error"] or "",
                    "last_tier": r["last_tier"] or "",
                    "last_fail_at": r["last_fail_at"] or "",
                }
            )

        # Totals for progress header
        totals = db.execute(
            text(
                """
                SELECT
                  count(*) FILTER (WHERE db.block_type = 'image'
                    AND coalesce(db.source_metadata->>'discarded','')
                        NOT IN ('true','True','1')) AS images,
                  count(*) FILTER (
                    WHERE db.block_type = 'image'
                      AND coalesce(db.source_metadata->>'discarded','')
                          NOT IN ('true','True','1')
                      AND db.source_metadata ? 'vision'
                      AND (
                        coalesce(db.source_metadata->'vision'->>'skipped','false')
                          IN ('true','True')
                        OR coalesce(db.source_metadata->'vision'->>'summary','') <> ''
                      )
                  ) AS visioned
                FROM document_blocks db
                JOIN books b ON b.id = db.book_id
                WHERE b.deleted_at IS NULL
                  AND """
                + chapter_split_confirmed_sql("b")
                + """
                  AND """
                + images_extract_confirmed_sql("b")
                + """
                """
            )
        ).mappings().one()
        images = int(totals["images"] or 0)
        visioned = int(totals["visioned"] or 0)

        return ok(
            {
                "items": items,
                "total": total,
                "limit": limit,
                "offset": offset,
                "queue_depth": _vision_queue_depth(),
                "queued_jobs": queued_jobs,
                "progress": {
                    "images": images,
                    "visioned": visioned,
                    "missing": max(0, images - visioned),
                    "pct": round(100.0 * visioned / images, 1) if images else 100.0,
                },
                "models": {
                    "batch": get_settings().vision_batch_model,
                    "complex": get_settings().vision_complex_model,
                },
            }
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("list missing vision failed")
        return JSONResponse(
            status_code=500,
            content=fail(f"list missing vision failed: {exc}", code=500),
        )


@router.post("/missing/{book_id}/{block_id}/annotate")
def annotate_missing_figure(
    book_id: UUID,
    block_id: UUID,
    tier: str = Query("complex", pattern="^(batch|complex)$"),
    force: bool = Query(True),
    async_mode: bool = Query(True),
    db: Session = Depends(get_db),
):
    """Convenience wrapper: queue/run annotate for one backlog figure."""
    from backend.adapters.vlm import VlmError
    from backend.services.document import DocumentNotFoundError
    from backend.services.vision_annotate import annotate_image_block
    from backend.tasks.vision import annotate_image_block_task

    try:
        book = get_active_book(db, book_id)
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    if not is_chapter_split_confirmed(book):
        return JSONResponse(
            status_code=409,
            content=fail(
                "章节划分尚未人工确认，暂不允许视觉批注。请先确认章节并点击同意。",
                code=409,
                data={
                    "reason": "chapter_split_unconfirmed",
                    "book_id": str(book_id),
                },
            ),
        )
    if not is_images_extract_confirmed(book):
        return JSONResponse(
            status_code=409,
            content=fail(
                "抽图结果尚未人工确认，暂不允许视觉批注。请先确认配图后再继续。",
                code=409,
                data={
                    "reason": "images_extract_unconfirmed",
                    "book_id": str(book_id),
                },
            ),
        )

    settings = get_settings()
    if not settings.vision_enabled:
        return JSONResponse(status_code=400, content=fail("视觉批注未启用", code=400))
    use_tier = "complex" if tier == "complex" else "batch"
    if async_mode:
        async_result = annotate_image_block_task.apply_async(
            args=[str(book_id), str(block_id), use_tier, force],
            queue="vision",
        )
        return ok(
            {
                "book_id": str(book_id),
                "block_id": str(block_id),
                "queue": "vision",
                "celery_task_id": async_result.id,
                "status": "queued",
                "tier": use_tier,
                "model": (
                    settings.vision_complex_model
                    if use_tier == "complex"
                    else settings.vision_batch_model
                ),
            }
        )
    try:
        out = annotate_image_block(
            db, book_id, block_id, tier=use_tier, force=force  # type: ignore[arg-type]
        )
        return ok(out)
    except VlmError as exc:
        return JSONResponse(status_code=503, content=fail(str(exc), code=503))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("图片不存在", code=404))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=500,
            content=fail(f"视觉批注失败: {exc}", code=500),
        )
