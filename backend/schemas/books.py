"""Book API schemas."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FileSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    content_type: str | None = None
    sha256: str
    size_bytes: int
    storage_path: str


class BookOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str = Field(description="书名")
    author: str | None = Field(default=None, description="作者")
    category: str | None = Field(default=None, description="分类")
    description: str | None = Field(default=None, description="简介")
    overview_summary: str | None = Field(default=None, description="书籍总览（LLM 生成）")
    knowledge_meta: dict = Field(
        default_factory=dict, description="知识增强元数据（含 overview 等）"
    )
    file_id: UUID | None = None
    cover_path: str | None = None
    status: str = Field(description="书籍状态：DRAFT/READY/PROCESSING/FAILED/DELETED")
    parse_status: str = Field(description="解析状态：PENDING/PARSING/PARSED/FAILED/CANCELLED")
    graph_status: str = Field(description="图谱状态：PENDING/EXTRACTING/COMPLETED/FAILED/CANCELLED")
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    file: FileSummary | None = Field(default=None, description="源文件信息")


class BookListOut(BaseModel):
    items: list[BookOut]
    total: int
    page: int
    page_size: int


class BookUpdate(BaseModel):
    title: str | None = Field(
        default=None, min_length=1, max_length=512, description="书名"
    )
    author: str | None = Field(default=None, max_length=256, description="作者")
    category: str | None = Field(default=None, max_length=128, description="分类")
    description: str | None = Field(default=None, description="简介")


class ExistingBookBrief(BaseModel):
    id: UUID
    title: str
    author: str | None = None
    created_at: datetime


class DuplicateFileOut(BaseModel):
    duplicate: bool = True
    file_id: UUID
    sha256: str
    filename: str
    existing_books: list[ExistingBookBrief]


class BatchTaskItem(BaseModel):
    book_id: UUID
    title: str
    task_id: UUID | None = None
    status: str | None = None
    reason: str | None = None


class BatchTaskOut(BaseModel):
    action: str
    started: list[BatchTaskItem]
    skipped: list[BatchTaskItem]
    started_count: int
    skipped_count: int
    candidate_count: int