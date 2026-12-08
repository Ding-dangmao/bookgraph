"""Graph / entity API schemas."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class KnowledgeUnitOut(BaseModel):
    id: UUID
    entity_id: UUID
    unit_type: str
    title: str | None = None
    content: str
    difficulty: str | None = None
    origin: str
    review_status: str
    confidence: float | None = None


class LearningDependencyOut(BaseModel):
    id: UUID
    source_entity_id: UUID
    target_entity_id: UUID
    source_name: str | None = None
    target_name: str | None = None
    dependency_type: str
    origin: str
    review_status: str
    confidence: float | None = None
    description: str | None = None


class EntityOut(BaseModel):
    id: UUID
    name: str
    canonical_name: str
    entity_type: str
    description: str | None = None
    confidence: float | None = None
    has_evidence: bool = False
    extraction_run_id: UUID | None = None
    domain: str | None = None
    aliases: list[str] = Field(default_factory=list)
    origin: str = "source_based"
    review_status: str = "pending"
    schema_version: str = "v2"


class RelationOut(BaseModel):
    id: UUID
    source_id: UUID
    target_id: UUID
    source_name: str | None = None
    target_name: str | None = None
    relation_type: str
    description: str | None = None
    confidence: float | None = None
    has_evidence: bool = False
    origin: str = "source_based"
    review_status: str = "pending"


class EvidenceOut(BaseModel):
    id: UUID
    book_id: UUID
    chapter_id: UUID | None = None
    block_id: UUID | None = None
    entity_id: UUID | None = None
    relation_id: UUID | None = None
    page_number: int | None = None
    quote: str | None = None
    source_type: str | None = None
    bbox: Any = None
    coord_system: str | None = None


class EntityDetailOut(EntityOut):
    relations: list[RelationOut] = Field(default_factory=list)
    evidence: list[EvidenceOut] = Field(default_factory=list)
    knowledge_units: list[KnowledgeUnitOut] = Field(default_factory=list)
    learning_dependencies: list[LearningDependencyOut] = Field(default_factory=list)


class EntityListOut(BaseModel):
    book_id: UUID
    items: list[EntityOut]
    total: int


class RelationListOut(BaseModel):
    book_id: UUID
    items: list[RelationOut]
    total: int


class GraphOut(BaseModel):
    book_id: UUID
    nodes: list[EntityOut] = Field(default_factory=list)
    edges: list[RelationOut] = Field(default_factory=list)
    total_nodes: int = 0
    total_edges: int = 0


class ReviewPatchIn(BaseModel):
    review_status: str = Field(description="pending | verified | rejected")
