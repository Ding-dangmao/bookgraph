"""TOC-guided chapter split schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class TocAnalyzeRequest(BaseModel):
    toc_pdf_pages: str = Field(
        ...,
        description='PDF page range for TOC, 1-based, e.g. "5-12" or "5,6,7"',
    )


class TocEntry(BaseModel):
    title: str
    level: int = Field(default=2, ge=1, le=6)
    print_page: int | None = Field(default=None, description="Printed page number from TOC")
    pdf_page_start: int | None = None
    pdf_page_end: int | None = None
    anchor_matched: bool = False


class TocAnchor(BaseModel):
    title: str
    print_page: int | None = None
    pdf_page: int | None = None
    offset: int | None = None


class TocDraft(BaseModel):
    toc_pdf_pages: str | None = None
    entries: list[TocEntry] = Field(default_factory=list)
    offset: int | None = None
    anchors: list[TocAnchor] = Field(default_factory=list)
    status: Literal["pending_pages", "draft", "calibrated", "applied"] = "draft"
    ocr_page_count: int | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class TocDraftUpdate(BaseModel):
    toc_pdf_pages: str | None = None
    entries: list[TocEntry] | None = None
    offset: int | None = None
    anchors: list[TocAnchor] | None = None
    status: Literal["draft", "calibrated", "applied"] | None = None


class TocApplyResult(BaseModel):
    book_id: str
    chapters: int
    reassigned_blocks: int
    offset: int | None = None
    entries: int
    summarize_queued: bool = False
    summarize_task_id: str | None = None
    cleared_section_summaries: int = 0
