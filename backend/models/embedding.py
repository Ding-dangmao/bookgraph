"""Embedding chunk storage for hybrid retrieval (pgvector)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from pgvector.sqlalchemy import Vector

from backend.core.config import get_settings
from backend.core.database import Base


def _dim() -> int:
    try:
        return int(get_settings().embedding_dim)
    except Exception:
        return 1024


class EmbeddingChunk(Base):
    __tablename__ = "embedding_chunks"
    __table_args__ = (
        UniqueConstraint("source_type", "source_id", name="uq_embedding_chunks_source"),
        Index("ix_embedding_chunks_book_id", "book_id"),
        Index("ix_embedding_chunks_entity_id", "entity_id"),
        Index("ix_embedding_chunks_source_type", "source_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    book_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=True
    )
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Dimension fixed at migration time; model uses settings for app code.
    embedding: Mapped[Any] = mapped_column(Vector(1024), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="BAAI/bge-m3")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
