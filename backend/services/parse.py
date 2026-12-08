"""Parse task orchestration and status helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.core.enums import BookStatus, ParseStatus, TaskLogLevel, TaskStatus, TaskType
from backend.models.book import Book
from backend.models.task import ParseTask, TaskLog
from backend.services.chapter_gate import (  # noqa: F401 — re-export for API/callers
    ChapterSplitUnconfirmedError,
    require_chapter_split_confirmed,
)


class ParseConflictError(RuntimeError):
    def __init__(self, task: ParseTask):
        super().__init__("parse already running")
        self.task = task


class ParseNotFoundError(LookupError):
    pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def get_active_book(db: Session, book_id: UUID) -> Book:
    book = db.scalar(
        select(Book)
        .options(joinedload(Book.file))
        .where(Book.id == book_id, Book.deleted_at.is_(None))
    )
    if book is None:
        raise ParseNotFoundError(f"book {book_id} not found")
    return book


def find_running_parse_task(db: Session, book_id: UUID) -> ParseTask | None:
    return db.scalar(
        select(ParseTask)
        .where(
            ParseTask.book_id == book_id,
            ParseTask.task_type == TaskType.PARSE.value,
            ParseTask.status.in_(
                [TaskStatus.PENDING.value, TaskStatus.PARSING.value]
            ),
        )
        .order_by(ParseTask.created_at.desc())
    )


def create_parse_task(
    db: Session,
    book: Book,
    *,
    params: dict[str, Any] | None = None,
) -> ParseTask:
    require_chapter_split_confirmed(book, action="发起解析")
    running = find_running_parse_task(db, book.id)
    if running is not None:
        raise ParseConflictError(running)

    task = ParseTask(
        book_id=book.id,
        task_type=TaskType.PARSE.value,
        status=TaskStatus.PENDING.value,
        stage="queued",
        progress=0,
        engine_name="mineru",
        params=params or {},
    )
    book.parse_status = ParseStatus.PENDING.value
    book.status = BookStatus.PROCESSING.value
    db.add(task)
    db.add(book)
    db.flush()
    add_task_log(db, task.id, "parse task created", level=TaskLogLevel.INFO)
    db.commit()
    db.refresh(task)
    return task


def bind_celery_task(db: Session, task_id: UUID, celery_task_id: str) -> ParseTask:
    task = db.get(ParseTask, task_id)
    if task is None:
        raise ParseNotFoundError(f"task {task_id} not found")
    task.celery_task_id = celery_task_id
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def add_task_log(
    db: Session,
    task_id: UUID,
    message: str,
    *,
    level: TaskLogLevel | str = TaskLogLevel.INFO,
    data: dict[str, Any] | None = None,
) -> None:
    log = TaskLog(
        task_id=task_id,
        level=level.value if isinstance(level, TaskLogLevel) else str(level),
        message=message,
        data=data or {},
    )
    db.add(log)


def update_task_progress(
    db: Session,
    task_id: UUID,
    *,
    status: str | None = None,
    stage: str | None = None,
    progress: int | None = None,
    error_message: str | None = None,
    engine_version: str | None = None,
    params_patch: dict[str, Any] | None = None,
    log_message: str | None = None,
) -> ParseTask:
    task = db.get(ParseTask, task_id)
    if task is None:
        raise ParseNotFoundError(f"task {task_id} not found")

    if status:
        task.status = status
        if status == TaskStatus.PARSING.value and task.started_at is None:
            task.started_at = _utcnow()
        if status in {
            TaskStatus.PARSED.value,
            TaskStatus.COMPLETED.value,
            TaskStatus.FAILED.value,
            TaskStatus.CANCELLED.value,
        }:
            task.finished_at = _utcnow()
    if stage is not None:
        task.stage = stage
    if progress is not None:
        task.progress = max(0, min(100, progress))
    if error_message is not None:
        task.error_message = error_message
    if engine_version is not None:
        task.engine_version = engine_version
    if params_patch:
        merged = dict(task.params or {})
        merged.update(params_patch)
        task.params = merged

    book = db.get(Book, task.book_id)
    if book is not None and status:
        if task.task_type == TaskType.EXTRACT_GRAPH.value:
            from backend.core.enums import GraphStatus

            if status == TaskStatus.EXTRACTING.value:
                book.graph_status = GraphStatus.EXTRACTING.value
                book.status = BookStatus.PROCESSING.value
            elif status == TaskStatus.COMPLETED.value:
                book.graph_status = GraphStatus.COMPLETED.value
                book.status = BookStatus.READY.value
            elif status == TaskStatus.FAILED.value:
                book.graph_status = GraphStatus.FAILED.value
                book.status = BookStatus.READY.value
            elif status == TaskStatus.CANCELLED.value:
                book.graph_status = GraphStatus.CANCELLED.value
                book.status = BookStatus.READY.value
        else:
            if status == TaskStatus.PARSING.value:
                book.parse_status = ParseStatus.PARSING.value
                book.status = BookStatus.PROCESSING.value
            elif status in {TaskStatus.PARSED.value, TaskStatus.COMPLETED.value}:
                book.parse_status = ParseStatus.PARSED.value
                book.status = BookStatus.READY.value
            elif status == TaskStatus.FAILED.value:
                book.parse_status = ParseStatus.FAILED.value
                book.status = BookStatus.FAILED.value
            elif status == TaskStatus.CANCELLED.value:
                book.parse_status = ParseStatus.CANCELLED.value
                book.status = BookStatus.READY.value
        db.add(book)

    db.add(task)
    if log_message:
        add_task_log(db, task_id, log_message)
    db.commit()
    db.refresh(task)
    return task


def get_task(db: Session, task_id: UUID) -> ParseTask:
    task = db.scalar(
        select(ParseTask)
        .options(joinedload(ParseTask.logs))
        .where(ParseTask.id == task_id)
    )
    if task is None:
        raise ParseNotFoundError(f"task {task_id} not found")
    return task


def list_recent_tasks(db: Session, *, limit: int = 50) -> list[ParseTask]:
    return list(
        db.scalars(
            select(ParseTask)
            .order_by(ParseTask.created_at.desc())
            .limit(limit)
        ).all()
    )


def task_to_dict(task: ParseTask, *, include_logs: bool = True) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": str(task.id),
        "book_id": str(task.book_id),
        "task_type": task.task_type,
        "celery_task_id": task.celery_task_id,
        "status": task.status,
        "stage": task.stage,
        "progress": task.progress,
        "engine_name": task.engine_name,
        "engine_version": task.engine_version,
        "params": task.params or {},
        "error_message": task.error_message,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
    }
    if include_logs:
        logs = sorted(task.logs or [], key=lambda x: x.created_at or _utcnow())
        payload["logs"] = [
            {
                "id": str(log.id),
                "level": log.level,
                "message": log.message,
                "data": log.data or {},
                "created_at": log.created_at.isoformat() if log.created_at else None,
            }
            for log in logs[-100:]
        ]
    return payload
