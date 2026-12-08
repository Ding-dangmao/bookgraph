"""Per-book knowledge restructure: rebuild TOC → summarize → overview."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from backend.models.book import Book
from backend.services.book_overview import summarize_book_overview
from backend.services.mineru_persist import rebuild_chapters_from_blocks
from backend.services.summarize_pipeline import summarize_book_full


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _patch_restructure(db: Session, book: Book, patch: dict[str, Any]) -> None:
    meta = dict(book.knowledge_meta or {})
    cur = dict(meta.get("restructure") or {})
    cur.update(patch)
    cur["updated_at"] = _utcnow()
    meta["restructure"] = cur
    book.knowledge_meta = meta
    db.add(book)
    db.commit()


def restructure_book(
    db: Session,
    *,
    book_id: UUID,
    force: bool = True,
    reindex: bool = False,
    celery_task_id: str | None = None,
) -> dict[str, Any]:
    from backend.services.chapter_gate import is_chapter_split_confirmed

    book = db.get(Book, book_id)
    if book is None:
        return {"ok": False, "error": "book not found"}
    if not is_chapter_split_confirmed(book):
        return {
            "ok": False,
            "skipped": True,
            "reason": "awaiting_chapter_confirm",
            "error": "章节划分尚未人工确认，禁止体系重构",
        }

    stats: dict[str, Any] = {}
    _patch_restructure(
        db,
        book,
        {
            "status": "running",
            "stage": "rebuild",
            "progress": 5,
            "celery_task_id": celery_task_id,
            "error": None,
        },
    )

    try:
        from sqlalchemy import func, select

        from backend.models.chapter import Chapter

        chapter_count = int(
            db.scalar(select(func.count()).select_from(Chapter).where(Chapter.book_id == book_id))
            or 0
        )
        meta = book.knowledge_meta or {}
        toc_guide = meta.get("toc_guide") or {}
        split_mode = str(meta.get("chapter_split_mode") or "").strip().lower()
        toc_applied = isinstance(toc_guide, dict) and toc_guide.get("status") == "applied"
        # toc_guided: never rebuild from MinerU headings until (and after) TOC apply.
        if toc_applied:
            rebuild_stats = {
                "skipped": True,
                "reason": "toc_guided",
                "chapters": chapter_count,
            }
        elif split_mode == "toc_guided":
            rebuild_stats = {
                "skipped": True,
                "reason": "awaiting_toc_guide",
                "chapters": chapter_count,
            }
        elif force or chapter_count <= 0:
            rebuild_stats = rebuild_chapters_from_blocks(db, book_id)
        else:
            rebuild_stats = {"skipped": True, "chapters": chapter_count}
        stats["rebuild"] = rebuild_stats
        book = db.get(Book, book_id)
        assert book is not None
        _patch_restructure(
            db,
            book,
            {"status": "running", "stage": "summarize", "progress": 35, "stats": deepcopy(stats)},
        )

        summarize_stats = summarize_book_full(
            db,
            book_id=book_id,
            sections=True,
            entities=True,
            chapters=True,
            force=force,
        )
        db.commit()
        stats["summarize"] = summarize_stats
        book = db.get(Book, book_id)
        assert book is not None
        _patch_restructure(
            db,
            book,
            {"status": "running", "stage": "overview", "progress": 75, "stats": deepcopy(stats)},
        )

        overview_stats = summarize_book_overview(db, book_id=book_id, force=force)
        db.commit()
        stats["overview"] = overview_stats

        embed_info = None
        if reindex:
            try:
                from backend.tasks.embeddings import index_embeddings

                async_result = index_embeddings.delay(str(book_id), False)
                embed_info = {"celery_task_id": async_result.id, "queued": True}
            except Exception as exc:  # noqa: BLE001
                embed_info = {"error": str(exc)[:300]}
        stats["reindex"] = embed_info

        book = db.get(Book, book_id)
        assert book is not None
        _patch_restructure(
            db,
            book,
            {
                "status": "done",
                "stage": "done",
                "progress": 100,
                "stats": deepcopy(stats),
                "error": None,
            },
        )
        return {"ok": True, "book_id": str(book_id), "stats": stats}
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        book = db.get(Book, book_id)
        if book is not None:
            _patch_restructure(
                db,
                book,
                {
                    "status": "failed",
                    "stage": "failed",
                    "progress": 100,
                    "error": str(exc)[:800],
                    "stats": deepcopy(stats),
                },
            )
        return {"ok": False, "book_id": str(book_id), "error": str(exc), "stats": stats}
