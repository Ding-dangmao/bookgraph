"""Graph extraction task orchestration."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.enums import (
    BookStatus,
    GraphStatus,
    ParseStatus,
    TaskLogLevel,
    TaskStatus,
    TaskType,
)
from backend.models.book import Book
from backend.models.task import ParseTask
from backend.services.document import DocumentNotFoundError, build_unified_document
from backend.services.chapter_gate import (
    ChapterSplitUnconfirmedError,
    require_chapter_split_confirmed,
)
from backend.services.parse import (
    ParseConflictError,
    ParseNotFoundError,
    add_task_log,
    bind_celery_task,
    get_active_book,
    task_to_dict,
    update_task_progress,
)


class ExtractNotReadyError(RuntimeError):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class ExtractConfigError(RuntimeError):
    pass


def find_running_extract_task(db: Session, book_id: UUID) -> ParseTask | None:
    return db.scalar(
        select(ParseTask)
        .where(
            ParseTask.book_id == book_id,
            ParseTask.task_type == TaskType.EXTRACT_GRAPH.value,
            ParseTask.status.in_(
                [TaskStatus.PENDING.value, TaskStatus.EXTRACTING.value]
            ),
        )
        .order_by(ParseTask.created_at.desc())
    )


def create_extract_task(
    db: Session,
    book: Book,
    *,
    params: dict[str, Any] | None = None,
) -> ParseTask:
    require_chapter_split_confirmed(book, action="发起知识抽取")
    if book.parse_status != ParseStatus.PARSED.value:
        raise ExtractNotReadyError("书籍尚未解析完成，无法抽取知识")

    doc = build_unified_document(db, book.id)
    if doc.total_blocks <= 0:
        raise ExtractNotReadyError("书籍没有可抽取的正文块")

    running = find_running_extract_task(db, book.id)
    if running is not None:
        raise ParseConflictError(running)

    task = ParseTask(
        book_id=book.id,
        task_type=TaskType.EXTRACT_GRAPH.value,
        status=TaskStatus.PENDING.value,
        stage="queued",
        progress=0,
        engine_name="docling-graph",
        params=params or {},
    )
    book.graph_status = GraphStatus.PENDING.value
    book.status = BookStatus.PROCESSING.value
    db.add(task)
    db.add(book)
    db.flush()
    add_task_log(db, task.id, "extract task created", level=TaskLogLevel.INFO)
    db.commit()
    db.refresh(task)
    return task


__all__ = [
    "DocumentNotFoundError",
    "ExtractConfigError",
    "ExtractNotReadyError",
    "ParseConflictError",
    "ParseNotFoundError",
    "bind_celery_task",
    "build_unified_document",
    "create_extract_task",
    "find_running_extract_task",
    "get_active_book",
    "task_to_dict",
    "update_task_progress",
]
