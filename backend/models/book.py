"""File and book models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.database import Base
from backend.core.enums import BookStatus, GraphStatus, ParseStatus
from backend.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.models.chapter import Chapter, DocumentBlock
    from backend.models.graph import GraphRun
    from backend.models.task import ParseTask


class FileObject(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "files"

    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    content_type: Mapped[str | None] = mapped_column(String(128))
    sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    storage_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    books: Mapped[list[Book]] = relationship(back_populates="file")


class Book(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "books"

    title: Mapped[str] = mapped_column(String(512), nullable=False)
    author: Mapped[str | None] = mapped_column(String(256))
    category: Mapped[str | None] = mapped_column(String(128), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    overview_summary: Mapped[str | None] = mapped_column(Text)
    knowledge_meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    file_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("files.id", ondelete="SET NULL")
    )
    cover_path: Mapped[str | None] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=BookStatus.DRAFT.value, index=True
    )
    parse_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ParseStatus.PENDING.value, index=True
    )
    graph_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=GraphStatus.PENDING.value, index=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    file: Mapped[FileObject | None] = relationship(back_populates="books")
    parse_tasks: Mapped[list[ParseTask]] = relationship(back_populates="book")
    chapters: Mapped[list[Chapter]] = relationship(back_populates="book")
    document_blocks: Mapped[list[DocumentBlock]] = relationship(back_populates="book")
    graph_runs: Mapped[list[GraphRun]] = relationship(back_populates="book")