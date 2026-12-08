"""Celery: parallel book knowledge restructure."""

from __future__ import annotations

from uuid import UUID

from backend.core.database import SessionLocal
from backend.services.restructure import restructure_book
from backend.workers.celery_app import celery_app


@celery_app.task(name="bookgraph.restructure_book", bind=True)
def restructure_book_task(
    self,
    book_id: str,
    force: bool = True,
    reindex: bool = False,
) -> dict:
    db = SessionLocal()
    try:
        return restructure_book(
            db,
            book_id=UUID(book_id),
            force=force,
            reindex=reindex,
            celery_task_id=getattr(self.request, "id", None),
        )
    finally:
        db.close()
