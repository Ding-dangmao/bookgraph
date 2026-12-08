#!/usr/bin/env python3
"""One-off: enrich-only for Hello-Agents (queue RR workers)."""

from __future__ import annotations

from uuid import UUID

from backend.core.database import SessionLocal
from backend.core.enums import (
    BookStatus,
    GraphStatus,
    TaskLogLevel,
    TaskStatus,
    TaskType,
)
from backend.models.book import Book
from backend.models.task import ParseTask
from backend.services.knowledge_enrich import enrich_book_knowledge
from backend.services.parse import add_task_log, update_task_progress

BOOK = UUID("f6eb1896-9a06-43d8-bc14-cfb4edc26765")
RUN = UUID("53eba8e5-5730-47a6-9f28-9cdabe6ae6d8")


def main() -> None:
    db = SessionLocal()
    book = db.get(Book, BOOK)
    task = ParseTask(
        book_id=BOOK,
        task_type=TaskType.EXTRACT_GRAPH.value,
        status=TaskStatus.PENDING.value,
        stage="enrich_queued",
        progress=0,
        engine_name="enrich-only",
        params={"mode": "enrich_only", "graph_run_id": str(RUN)},
    )
    if book is not None:
        book.graph_status = GraphStatus.PENDING.value
        book.status = BookStatus.PROCESSING.value
        db.add(book)
    db.add(task)
    db.flush()
    add_task_log(db, task.id, "enrich-only task created", level=TaskLogLevel.INFO)
    db.commit()
    tid = task.id
    print(f"STARTED_TASK={tid}", flush=True)

    try:
        update_task_progress(
            db,
            tid,
            status=TaskStatus.EXTRACTING.value,
            stage="enrich",
            progress=10,
            log_message="enrich queue start (workers=3 gap=400ms)",
        )
        stats = enrich_book_knowledge(
            db, book_id=BOOK, graph_run_id=RUN, max_entities=40
        )
        db.commit()
        update_task_progress(
            db,
            tid,
            status=TaskStatus.COMPLETED.value,
            stage="done",
            progress=100,
            params_patch={"enrich_stats": stats, "mode": "enrich_only"},
            log_message=(
                f"enrich done units={stats.get('units')} "
                f"ents={stats.get('enriched_entities')} "
                f"fail={stats.get('failed_entities')} "
                f"requeues={stats.get('requeues')}"
            ),
        )
        print("DONE", stats, flush=True)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        update_task_progress(
            db,
            tid,
            status=TaskStatus.FAILED.value,
            stage="failed",
            error_message=str(exc)[:4000],
            log_message=f"enrich failed: {exc}",
        )
        print("FAILED", exc, flush=True)
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
