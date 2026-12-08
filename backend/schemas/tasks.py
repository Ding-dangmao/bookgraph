"""Task API schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ParseRequest(BaseModel):
    page_range: str | None = Field(default=None, description="MinerU page range, e.g. 1-3")
    tier: str | None = Field(default=None, description="flash/basic/standard/advanced")
    ocr_mode: str | None = Field(default=None, description="auto/txt/ocr")
    parse_mode: str | None = Field(
        default=None,
        description=(
            "empty=legacy flash; code_preserve=教程/代码书保真"
            "（更高 tier + fence/启发式提升为 CODE 块，供 TOPC 还原示例）"
        ),
    )


class TaskLogOut(BaseModel):
    id: str
    level: str
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    created_at: str | None = None


class TaskOut(BaseModel):
    id: str
    book_id: str
    task_type: str
    celery_task_id: str | None = None
    status: str
    stage: str | None = None
    progress: int = 0
    engine_name: str | None = None
    engine_version: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    logs: list[TaskLogOut] = Field(default_factory=list)
