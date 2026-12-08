"""Auto parse / extract after book ingest."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from backend.adapters.docling_graph.client import get_docling_graph_client
from backend.core.config import get_settings
from backend.models.book import Book
from backend.services.extract import (
    ExtractNotReadyError,
    create_extract_task,
    find_running_extract_task,
)
from backend.services.parse import (
    ParseConflictError,
    bind_celery_task,
    create_parse_task,
    get_active_book,
    task_to_dict,
)

logger = logging.getLogger(__name__)


def enqueue_doclayout_for_book(
    book_id: UUID | str,
    parse_task_id: UUID | str | None = None,
) -> dict[str, Any] | None:
    """Enqueue DocLayout extract in parallel with MinerU parse (after chapter confirm)."""
    settings = get_settings()
    if not settings.doclayout_enabled or not settings.doclayout_replace_mineru_images:
        return None
    from backend.tasks.doclayout import extract_book_images_task

    async_result = extract_book_images_task.delay(
        str(book_id),
        str(parse_task_id) if parse_task_id else None,
    )
    logger.info(
        "doclayout queued book=%s parse_task=%s celery=%s",
        book_id,
        parse_task_id,
        async_result.id,
    )
    return {
        "book_id": str(book_id),
        "parse_task_id": str(parse_task_id) if parse_task_id else None,
        "celery_task_id": async_result.id,
        "status": "queued",
    }


def enqueue_parse_for_book(
    db: Session,
    book: Book,
    *,
    params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Create + delay parse; also queue DocLayout image extract in parallel."""
    from backend.tasks.parse import parse_book as parse_book_task

    try:
        task = create_parse_task(db, book, params=params or {})
        async_result = parse_book_task.delay(str(task.id))
        task = bind_celery_task(db, task.id, async_result.id)
        out = task_to_dict(task, include_logs=False)
        try:
            dl = enqueue_doclayout_for_book(book.id, task.id)
            if isinstance(out, dict):
                out["doclayout_task"] = dl
        except Exception as exc:  # noqa: BLE001
            logger.warning("doclayout enqueue failed book=%s: %s", book.id, exc)
        return out
    except ParseConflictError as exc:
        logger.info("auto parse skipped (conflict) book=%s task=%s", book.id, exc.task.id)
        return task_to_dict(exc.task, include_logs=False)


def maybe_auto_parse_after_upload(db: Session, book_id: UUID) -> dict[str, Any] | None:
    settings = get_settings()
    if not settings.auto_parse_on_upload:
        return None
    book = get_active_book(db, book_id)
    if book.file_id is None:
        return None
    from backend.services.chapter_gate import is_chapter_split_confirmed

    meta = book.knowledge_meta or {}
    if not is_chapter_split_confirmed(book):
        logger.info("auto parse deferred until chapter split confirm book=%s", book_id)
        return {
            "skipped": True,
            "reason": "awaiting_chapter_confirm",
            "book_id": str(book_id),
        }
    # 目录引导：先划章，apply 后再解析挂块
    if str(meta.get("chapter_split_mode") or "").strip().lower() == "toc_guided":
        toc = meta.get("toc_guide") if isinstance(meta.get("toc_guide"), dict) else {}
        if (toc or {}).get("status") != "applied":
            logger.info(
                "auto parse deferred until toc apply book=%s",
                book_id,
            )
            return {
                "skipped": True,
                "reason": "awaiting_toc_guide",
                "book_id": str(book_id),
            }
    return enqueue_parse_for_book(
        db,
        book,
        params={"triggered_by": "auto_on_upload"},
    )


def maybe_auto_embed_after_parse(book_id: UUID | str) -> dict[str, Any] | None:
    """Enqueue document_block (+ existing graph/summary) embeddings without waiting for graph.

    Runs on the dedicated ``embed`` Celery queue so it can proceed while extract /
    restructure / vision occupy the main worker.
    """
    settings = get_settings()
    if not settings.auto_embed_on_parse:
        return None
    try:
        from backend.services.embedding_client import embedding_health
        from backend.tasks.embeddings import index_embeddings

        if not embedding_health():
            logger.warning("auto embed skipped: embedding service unhealthy book=%s", book_id)
            return {"skipped": True, "reason": "embedding_unhealthy", "book_id": str(book_id)}
        async_result = index_embeddings.delay(str(book_id), True)
        logger.info(
            "auto embed queued book=%s celery=%s queue=embed",
            book_id,
            async_result.id,
        )
        return {
            "book_id": str(book_id),
            "celery_task_id": async_result.id,
            "include_blocks": True,
            "status": "queued",
            "queue": "embed",
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("auto embed enqueue failed book=%s: %s", book_id, exc)
        return {"ok": False, "error": str(exc)[:300]}


def maybe_auto_extract_after_parse(db: Session, book_id: UUID) -> dict[str, Any] | None:
    settings = get_settings()
    if not settings.auto_extract_on_parse:
        return None
    try:
        if not get_docling_graph_client().health():
            logger.warning(
                "auto extract skipped: docling-graph / LLM not configured (book=%s)",
                book_id,
            )
            return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("auto extract health check failed book=%s: %s", book_id, exc)
        return None

    from backend.tasks.extract import extract_graph as extract_graph_task

    try:
        from backend.services.chapter_gate import is_chapter_split_confirmed

        book = get_active_book(db, book_id)
        if not is_chapter_split_confirmed(book):
            logger.info("auto extract deferred until chapter split confirm book=%s", book_id)
            return {"skipped": True, "reason": "awaiting_chapter_confirm"}
        running = find_running_extract_task(db, book_id)
        if running is not None:
            logger.info("auto extract skipped (already running) book=%s", book_id)
            return task_to_dict(running, include_logs=False)

        task = create_extract_task(
            db,
            book,
            params={"triggered_by": "auto_after_parse"},
        )
        async_result = extract_graph_task.delay(str(task.id))
        task = bind_celery_task(db, task.id, async_result.id)
        logger.info("auto extract queued book=%s task=%s", book_id, task.id)
        return task_to_dict(task, include_logs=False)
    except ExtractNotReadyError as exc:
        logger.warning("auto extract not ready book=%s: %s", book_id, exc.message)
        return None
    except ParseConflictError as exc:
        logger.info("auto extract conflict book=%s task=%s", book_id, exc.task.id)
        return task_to_dict(exc.task, include_logs=False)
    except Exception as exc:  # noqa: BLE001
        logger.exception("auto extract failed to enqueue book=%s: %s", book_id, exc)
        return None


def maybe_auto_restructure_after_extract(
    db: Session,
    book_id: UUID,
    *,
    force: bool = False,
    reindex: bool = False,
) -> dict[str, Any] | None:
    """Queue rebuild→summarize→overview after graph extract succeeds."""
    from datetime import datetime, timezone

    settings = get_settings()
    if not settings.auto_restructure_after_extract:
        return None

    book = db.get(Book, book_id)
    if book is None or book.deleted_at is not None:
        return None

    from backend.services.chapter_gate import is_chapter_split_confirmed

    meta = dict(book.knowledge_meta or {})
    if not is_chapter_split_confirmed(book):
        logger.info("auto restructure deferred until chapter split confirm book=%s", book_id)
        return {"skipped": True, "reason": "awaiting_chapter_confirm"}
    rest = meta.get("restructure") if isinstance(meta.get("restructure"), dict) else {}
    if rest.get("status") == "running":
        logger.info("auto restructure skipped (running) book=%s", book_id)
        return {"skipped": True, "reason": "running", "celery_task_id": rest.get("celery_task_id")}
    if (
        not force
        and rest.get("status") == "done"
        and (book.overview_summary or "").strip()
    ):
        logger.info("auto restructure skipped (already done) book=%s", book_id)
        return {"skipped": True, "reason": "done"}

    from backend.tasks.restructure import restructure_book_task

    meta["restructure"] = {
        "status": "queued",
        "stage": "queued",
        "progress": 0,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "error": None,
        "triggered_by": "auto_after_extract",
    }
    book.knowledge_meta = meta
    db.add(book)
    db.commit()

    async_result = restructure_book_task.delay(str(book_id), force, reindex)
    meta = dict(book.knowledge_meta or {})
    meta["restructure"] = {
        **(meta.get("restructure") or {}),
        "celery_task_id": async_result.id,
        "status": "queued",
    }
    book.knowledge_meta = meta
    db.add(book)
    db.commit()
    logger.info(
        "auto restructure queued book=%s celery=%s force=%s",
        book_id,
        async_result.id,
        force,
    )
    return {
        "book_id": str(book_id),
        "celery_task_id": async_result.id,
        "status": "queued",
    }
