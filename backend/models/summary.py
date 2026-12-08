"""Section and entity original-text summaries."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base
from backend.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class SectionSummary(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "section_summaries"
    __table_args__ = (
        Index("ix_section_summaries_book_chapter", "book_id", "chapter_id", "order_index"),
    )

    book_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chapter_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chapters.id", ondelete="SET NULL")
    )
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    heading_title: Mapped[str | None] = mapped_column(String(1024))
    block_id_start: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_blocks.id", ondelete="SET NULL")
    )
    block_id_end: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_blocks.id", ondelete="SET NULL")
    )
    source_text_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    summary_meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )


class EntityTextSummary(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "entity_text_summaries"
    __table_args__ = (
        UniqueConstraint("entity_id", "book_id", name="uq_entity_text_summaries_entity_book"),
        Index("ix_entity_text_summaries_book_id", "book_id"),
        Index("ix_entity_text_summaries_entity_id", "entity_id"),
    )

    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=False
    )
    book_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    block_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_text_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    summary_meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
