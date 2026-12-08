"""Celery task: section / entity / chapter summarization (+ optional reindex)."""

from __future__ import annotations

from uuid import UUID

from backend.core.database import SessionLocal
from backend.services.summarize_pipeline import summarize_book_full
from backend.workers.celery_app import celery_app


@celery_app.task(name="bookgraph.summarize_book", bind=True)
def summarize_book_task(
    self,
    book_id: str,
    sections: bool = True,
    entities: bool = True,
    chapters: bool = True,
    force: bool = False,
    reindex: bool = False,
    include_blocks: bool = False,
) -> dict:
    db = SessionLocal()
    try:
        from backend.services.chapter_gate import (
            ChapterSplitUnconfirmedError,
            require_book_chapter_confirmed,
        )

        try:
            require_book_chapter_confirmed(db, book_id, action="摘要")
        except ChapterSplitUnconfirmedError as exc:
            return {
                "ok": False,
                "skipped": True,
                "reason": "awaiting_chapter_confirm",
                "error": str(exc),
            }
        except LookupError as exc:
            return {"ok": False, "error": str(exc)}

        stats = summarize_book_full(
            db,
            book_id=UUID(book_id),
            sections=sections,
            entities=entities,
            chapters=chapters,
            force=force,
        )
        db.commit()
        embed_stats = None
        if reindex:
            try:
                from backend.tasks.embeddings import index_embeddings

                async_result = index_embeddings.delay(book_id, include_blocks)
                embed_stats = {"celery_task_id": async_result.id, "queued": True}
            except Exception as exc:  # noqa: BLE001
                embed_stats = {"error": str(exc)[:300]}
        return {"ok": True, "stats": stats, "reindex": embed_stats}
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return {"ok": False, "error": str(exc)}
    finally:
        db.close()
