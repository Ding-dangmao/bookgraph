"""Qwen vision annotate queue (Celery queue ``vision``).

Enqueue after DocLayout persist or via API. Worker should consume::

    celery -A backend.workers.celery_app.celery_app worker -Q vision,celery -c 1
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from backend.core.config import get_settings

logger = logging.getLogger(__name__)

VISION_QUEUE = "vision"


def enqueue_book_vision_annotate(
    book_id: UUID | str,
    *,
    tier: str = "batch",
    force: bool = False,
    limit: int = 500,
    chapter_ids: list[str] | None = None,
    only_missing: bool = True,
) -> dict[str, Any] | None:
    """Push a book-level annotate job onto the dedicated ``vision`` queue (Qwen)."""
    settings = get_settings()
    if not settings.vision_enabled:
        return None

    from backend.core.database import SessionLocal
    from backend.models.book import Book
    from backend.services.chapter_gate import is_chapter_split_confirmed
    from backend.services.images_gate import is_images_extract_confirmed

    bid = UUID(str(book_id))
    db = SessionLocal()
    try:
        book = db.get(Book, bid)
        if book is None or book.deleted_at is not None:
            return {
                "skipped": True,
                "reason": "book_not_found",
                "book_id": str(bid),
            }
        if not is_chapter_split_confirmed(book):
            logger.info("vision enqueue skipped (chapter unconfirmed) book=%s", bid)
            return {
                "skipped": True,
                "reason": "awaiting_chapter_confirm",
                "book_id": str(bid),
            }
        if not is_images_extract_confirmed(book):
            logger.info("vision enqueue skipped (images unconfirmed) book=%s", bid)
            return {
                "skipped": True,
                "reason": "awaiting_images_confirm",
                "book_id": str(bid),
            }
    finally:
        db.close()

    from backend.tasks.vision import annotate_book_images_task

    async_result = annotate_book_images_task.apply_async(
        args=[
            str(book_id),
            tier,
            force,
            limit,
            list(chapter_ids or []),
            only_missing,
        ],
        queue=VISION_QUEUE,
    )
    logger.info(
        "vision queued book=%s celery=%s tier=%s model=%s",
        book_id,
        async_result.id,
        tier,
        settings.vision_batch_model if tier != "complex" else settings.vision_complex_model,
    )
    return {
        "book_id": str(book_id),
        "celery_task_id": async_result.id,
        "queue": VISION_QUEUE,
        "status": "queued",
        "provider": "qwen",
        "model": settings.vision_batch_model if tier != "complex" else settings.vision_complex_model,
        "tier": tier,
        "force": force,
        "limit": limit,
        "only_missing": only_missing,
        "cache": {
            "authoritative": "postgres:document_blocks.source_metadata.vision",
            "vlm_response_cache": "redis:bookgraph:vision:cache:*",
            "job_queue": f"redis/celery:{VISION_QUEUE}",
            "images": "minio:parses/.../images/doclayout_*",
        },
    }


def maybe_enqueue_vision_after_parse(book_id: UUID) -> dict[str, Any] | None:
    """After parse/DocLayout: wait for human image confirm (do not auto-run Vision).

    When ``VISION_AUTO_ON_PARSE`` is enabled, mark the book as awaiting image
    confirmation. Vision is enqueued only via ``confirm_images_and_start_vision``.
    """
    settings = get_settings()
    if not settings.vision_enabled or not settings.vision_auto_on_parse:
        return None

    from backend.core.database import SessionLocal
    from backend.services.images_gate import (
        is_images_extract_confirmed,
        mark_awaiting_images_confirm,
    )

    db = SessionLocal()
    try:
        from backend.models.book import Book

        book = db.get(Book, book_id)
        if book is not None and is_images_extract_confirmed(book):
            # Already confirmed (e.g. re-parse): queue Vision directly.
            return enqueue_book_vision_annotate(
                book_id,
                tier="batch",
                force=False,
                limit=int(settings.vision_auto_limit or 500),
                only_missing=True,
            )
        return mark_awaiting_images_confirm(db, book_id)
    finally:
        db.close()


def confirm_images_and_start_vision(
    db,
    book_id: UUID | str,
    *,
    tier: str = "batch",
    force: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Human confirms extracted figures → set flag → enqueue Vision."""
    from backend.services.images_gate import mark_images_extract_confirmed
    from backend.services.parse import get_active_book

    settings = get_settings()
    book = get_active_book(db, UUID(str(book_id)))
    confirmed = mark_images_extract_confirmed(db, book)
    if not settings.vision_enabled:
        return {**confirmed, "vision": {"skipped": True, "reason": "vision_disabled"}}

    queued = enqueue_book_vision_annotate(
        book.id,
        tier=tier,
        force=force,
        limit=int(limit if limit is not None else settings.vision_auto_limit or 500),
        only_missing=True,
    )
    return {**confirmed, "vision": queued or {"skipped": True, "reason": "enqueue_failed"}}


__all__ = [
    "VISION_QUEUE",
    "enqueue_book_vision_annotate",
    "maybe_enqueue_vision_after_parse",
    "confirm_images_and_start_vision",
]
