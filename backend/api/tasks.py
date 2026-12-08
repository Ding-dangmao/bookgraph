"""Parse / extract task APIs."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from backend.adapters.mineru.client import get_mineru_client
from backend.core.database import get_db
from backend.core.enums import TaskStatus
from backend.core.response import fail, ok
from backend.services.parse import (
    ParseNotFoundError,
    get_task,
    list_recent_tasks,
    task_to_dict,
    update_task_progress,
)
from backend.workers.celery_app import celery_app

router = APIRouter(tags=["tasks"])


@router.get("/tasks")
def list_tasks(limit: int = Query(50, ge=1, le=200, description="返回最近多少条任务"), db: Session = Depends(get_db)):
    tasks = list_recent_tasks(db, limit=limit)
    return ok([task_to_dict(t, include_logs=False) for t in tasks])


@router.get("/tasks/{task_id}")
def get_task_detail(task_id: UUID, db: Session = Depends(get_db)):
    try:
        task = get_task(db, task_id)
        return ok(task_to_dict(task, include_logs=True))
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("任务不存在", code=404))


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: UUID, db: Session = Depends(get_db)):
    try:
        task = get_task(db, task_id)
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("任务不存在", code=404))

    if task.status in {
        TaskStatus.COMPLETED.value,
        TaskStatus.PARSED.value,
        TaskStatus.FAILED.value,
        TaskStatus.CANCELLED.value,
    }:
        return ok(task_to_dict(task), message="task already finished")

    if task.celery_task_id:
        celery_app.control.revoke(task.celery_task_id, terminate=True)

    mineru_task_id = (task.params or {}).get("mineru_task_id")
    if mineru_task_id:
        try:
            get_mineru_client().cancel(str(mineru_task_id))
        except Exception:
            pass

    task = update_task_progress(
        db,
        task_id,
        status=TaskStatus.CANCELLED.value,
        stage="cancelled",
        log_message="task cancelled by user",
    )
    return ok(task_to_dict(task))
