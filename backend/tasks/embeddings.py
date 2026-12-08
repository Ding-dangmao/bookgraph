"""Celery task: index embeddings for a book."""

from __future__ import annotations

from uuid import UUID

from backend.core.database import SessionLocal
from backend.services.embedding_client import EmbeddingError
from backend.services.embedding_index import index_book_embeddings
from backend.workers.celery_app import celery_app


@celery_app.task(name="bookgraph.index_embeddings", bind=True)
def index_embeddings(self, book_id: str, include_blocks: bool = True) -> dict:
    db = SessionLocal()
    try:
        from backend.services.chapter_gate import (
            ChapterSplitUnconfirmedError,
            require_book_chapter_confirmed,
        )

        try:
            require_book_chapter_confirmed(db, book_id, action="向量索引")
        except ChapterSplitUnconfirmedError as exc:
            return {
                "ok": False,
                "skipped": True,
                "reason": "awaiting_chapter_confirm",
                "error": str(exc),
            }
        except LookupError as exc:
            return {"ok": False, "error": str(exc)}

        stats = index_book_embeddings(
            db,
            UUID(book_id),
            include_blocks=include_blocks,
        )
        return {"ok": True, "stats": stats}
    except EmbeddingError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return {"ok": False, "error": str(exc)}
    finally:
        db.close()
