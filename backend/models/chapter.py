"""Chapter tree and document blocks."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.database import Base
from backend.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.models.book import Book


class Chapter(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "chapters"
    __table_args__ = (
        Index("ix_chapters_book_parent_order", "book_id", "parent_id", "order_index"),
    )

    book_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chapters.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(1024), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    summary: Mapped[str | None] = mapped_column(Text)
    summary_meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )

    book: Mapped[Book] = relationship(back_populates="chapters")
    parent: Mapped[Chapter | None] = relationship(
        remote_side="Chapter.id", back_populates="children"
    )
    children: Mapped[list[Chapter]] = relationship(back_populates="parent")
    blocks: Mapped[list[DocumentBlock]] = relationship(back_populates="chapter")


class DocumentBlock(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "document_blocks"
    __table_args__ = (
        Index(
            "ix_document_blocks_book_chapter_order",
            "book_id",
            "chapter_id",
            "order_index",
        ),
    )

    book_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chapter_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chapters.id", ondelete="SET NULL"), index=True
    )
    # All chapters this block belongs to (PDF-page hang; boundary pages may share).
    # chapter_id is the primary (deepest) membership for backward compatibility.
    chapter_ids: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    block_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    content: Mapped[str | None] = mapped_column(Text)
    # Authoritative PDF display page (1-based). Used for TOC hang / image hang.
    page_number: Mapped[int | None] = mapped_column(Integer)
    # Optional print-page label only — NEVER use for hanging after TOC changes.
    print_page_number: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONB)
    coord_system: Mapped[str | None] = mapped_column(String(64))
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )

    book: Mapped[Book] = relationship(back_populates="document_blocks")
    chapter: Mapped[Chapter | None] = relationship(back_populates="blocks")