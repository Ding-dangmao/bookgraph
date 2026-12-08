"""Knowledge graph entities, relations, evidence, units, learning deps."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.database import Base
from backend.core.enums import (
    GraphStatus,
    KnowledgeOrigin,
    ReviewStatus,
)
from backend.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.models.book import Book


class GraphRun(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "graph_runs"

    book_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True
    )
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False, default="v2")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=GraphStatus.PENDING.value, index=True
    )
    engine_version: Mapped[str | None] = mapped_column(String(64))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text)

    book: Mapped[Book] = relationship(back_populates="graph_runs")
    entities: Mapped[list[Entity]] = relationship(back_populates="extraction_run")
    relations: Mapped[list[Relation]] = relationship(back_populates="extraction_run")
    knowledge_units: Mapped[list[KnowledgeUnit]] = relationship(back_populates="extraction_run")


class Entity(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "entities"
    __table_args__ = (
        Index("ix_entities_type_canonical", "entity_type", "canonical_name"),
    )

    canonical_name: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    extraction_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("graph_runs.id", ondelete="SET NULL"), index=True
    )
    has_evidence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    domain: Mapped[str | None] = mapped_column(String(128))
    aliases: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    origin: Mapped[str] = mapped_column(
        String(32), nullable=False, default=KnowledgeOrigin.SOURCE_BASED.value, index=True
    )
    review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ReviewStatus.PENDING.value, index=True
    )
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v2")

    extraction_run: Mapped[GraphRun | None] = relationship(back_populates="entities")
    outgoing_relations: Mapped[list[Relation]] = relationship(
        back_populates="source",
        foreign_keys="Relation.source_id",
    )
    incoming_relations: Mapped[list[Relation]] = relationship(
        back_populates="target",
        foreign_keys="Relation.target_id",
    )
    evidence_items: Mapped[list[Evidence]] = relationship(back_populates="entity")
    book_links: Mapped[list[EntityBook]] = relationship(
        back_populates="entity", cascade="all, delete-orphan"
    )
    knowledge_units: Mapped[list[KnowledgeUnit]] = relationship(
        back_populates="entity", cascade="all, delete-orphan"
    )
    outgoing_learning_deps: Mapped[list[LearningDependency]] = relationship(
        back_populates="source",
        foreign_keys="LearningDependency.source_entity_id",
        cascade="all, delete-orphan",
    )
    incoming_learning_deps: Mapped[list[LearningDependency]] = relationship(
        back_populates="target",
        foreign_keys="LearningDependency.target_entity_id",
        cascade="all, delete-orphan",
    )


class Relation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "relations"
    __table_args__ = (
        Index(
            "ix_relations_source_target_type",
            "source_id",
            "target_id",
            "relation_type",
        ),
    )

    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=False
    )
    target_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=False
    )
    relation_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    extraction_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("graph_runs.id", ondelete="SET NULL"), index=True
    )
    has_evidence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    origin: Mapped[str] = mapped_column(
        String(32), nullable=False, default=KnowledgeOrigin.SOURCE_BASED.value, index=True
    )
    review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ReviewStatus.PENDING.value, index=True
    )

    source: Mapped[Entity] = relationship(
        back_populates="outgoing_relations", foreign_keys=[source_id]
    )
    target: Mapped[Entity] = relationship(
        back_populates="incoming_relations", foreign_keys=[target_id]
    )
    extraction_run: Mapped[GraphRun | None] = relationship(back_populates="relations")
    evidence_items: Mapped[list[Evidence]] = relationship(back_populates="relation")


class KnowledgeUnit(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """L3 structured learning content attached to an entity."""

    __tablename__ = "knowledge_units"
    __table_args__ = (
        Index("ix_knowledge_units_entity_type", "entity_id", "unit_type"),
    )

    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    unit_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(512))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    difficulty: Mapped[str | None] = mapped_column(String(32))
    origin: Mapped[str] = mapped_column(
        String(32), nullable=False, default=KnowledgeOrigin.LLM_SUPPLEMENTED.value, index=True
    )
    review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ReviewStatus.PENDING.value, index=True
    )
    confidence: Mapped[float | None] = mapped_column(Float)
    extraction_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("graph_runs.id", ondelete="SET NULL"), index=True
    )

    entity: Mapped[Entity] = relationship(back_populates="knowledge_units")
    extraction_run: Mapped[GraphRun | None] = relationship(back_populates="knowledge_units")


class LearningDependency(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """L4 teaching dependencies — separate from textbook relations."""

    __tablename__ = "learning_dependencies"
    __table_args__ = (
        Index(
            "ix_learning_deps_source_target",
            "source_entity_id",
            "target_entity_id",
            "dependency_type",
        ),
    )

    source_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dependency_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    origin: Mapped[str] = mapped_column(
        String(32), nullable=False, default=KnowledgeOrigin.GRAPH_INFERRED.value, index=True
    )
    review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ReviewStatus.PENDING.value, index=True
    )
    confidence: Mapped[float | None] = mapped_column(Float)
    description: Mapped[str | None] = mapped_column(Text)
    book_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), index=True
    )
    extraction_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("graph_runs.id", ondelete="SET NULL"), index=True
    )

    source: Mapped[Entity] = relationship(
        back_populates="outgoing_learning_deps", foreign_keys=[source_entity_id]
    )
    target: Mapped[Entity] = relationship(
        back_populates="incoming_learning_deps", foreign_keys=[target_entity_id]
    )


class Evidence(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "evidence"

    book_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chapter_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chapters.id", ondelete="SET NULL")
    )
    block_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_blocks.id", ondelete="SET NULL"), index=True
    )
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), index=True
    )
    relation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("relations.id", ondelete="CASCADE"), index=True
    )
    page_number: Mapped[int | None] = mapped_column(Integer)
    quote: Mapped[str | None] = mapped_column(Text)
    bbox: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONB)
    coord_system: Mapped[str | None] = mapped_column(String(64))
    source_offset: Mapped[int | None] = mapped_column(Integer)
    source_type: Mapped[str | None] = mapped_column(String(32))
    graph_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("graph_runs.id", ondelete="SET NULL")
    )

    entity: Mapped[Entity | None] = relationship(back_populates="evidence_items")
    relation: Mapped[Relation | None] = relationship(back_populates="evidence_items")


class EntityBook(Base, TimestampMixin):
    """Many-to-many: entity appears across multiple books."""

    __tablename__ = "entity_books"
    __table_args__ = (UniqueConstraint("entity_id", "book_id", name="uq_entity_books"),)

    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("entities.id", ondelete="CASCADE"),
        primary_key=True,
    )
    book_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("books.id", ondelete="CASCADE"),
        primary_key=True,
    )

    entity: Mapped[Entity] = relationship(back_populates="book_links")
