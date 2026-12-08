"""Unified document schemas for reading and downstream adapters."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class UnifiedBlock(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    block_type: str
    content: str | None = None
    page_number: int | None = None
    print_page_number: int | None = None
    bbox: Any = None
    coord_system: str | None = None
    order_index: int = 0
    source_metadata: dict[str, Any] = Field(default_factory=dict)
    chapter_id: UUID | None = None
    # All chapters this block hangs on (PDF page may sit on a boundary / ancestry chain).
    # Remount is driven by page_number + chapter page_start/end only.
    chapter_ids: list[UUID] = Field(default_factory=list)
    # Relative API path for IMAGE blocks, e.g. /api/books/{id}/images/{block_id}
    image_url: str | None = None


class UnifiedSectionSummary(BaseModel):
    id: UUID
    heading_title: str | None = None
    summary: str
    order_index: int = 0
    page_start: int | None = None
    page_end: int | None = None


class UnifiedChapter(BaseModel):
    id: UUID
    title: str
    level: int = 1
    order_index: int = 0
    page_start: int | None = None
    page_end: int | None = None
    parent_id: UUID | None = None
    block_count: int = 0
    summary: str | None = None
    section_summaries: list[UnifiedSectionSummary] = Field(default_factory=list)
    blocks: list[UnifiedBlock] = Field(default_factory=list)
    children: list[UnifiedChapter] = Field(default_factory=list)


class UnifiedDocument(BaseModel):
    book_id: UUID
    title: str
    parse_status: str
    graph_status: str
    file_content_type: str | None = None
    file_filename: str | None = None
    is_pdf: bool = False
    chapters: list[UnifiedChapter] = Field(default_factory=list)
    total_chapters: int = 0
    total_blocks: int = 0
    include_blocks: bool = True
    meta: dict[str, Any] = Field(default_factory=dict)


class BlockListOut(BaseModel):
    book_id: UUID
    chapter_id: UUID | None = None
    blocks: list[UnifiedBlock]
    total: int
    limit: int | None = None
    offset: int = 0
