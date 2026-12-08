"""Pydantic extraction template constrained to BookGraph entity/relation enums.

Uses the same constrained-schema approach as Docling-Graph templates
(fixed EntityType / RelationType; no free-form types).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

EntityTypeLiteral = Literal[
    "Concept",
    "Algorithm",
    "DataStructure",
    "Technology",
    "Theory",
    "Formula",
    "Method",
    "Person",
]

RelationTypeLiteral = Literal[
    "IS_A",
    "PART_OF",
    "DEPENDS_ON",
    "IMPLEMENTS",
    "USES",
    "CONTRASTS_WITH",
    "RELATED_TO",
    "DERIVED_FROM",
    "BELONGS_TO",
    "EXPLAINS",
    "CALLS_BEFORE",
    "REQUIRES_BEFORE",
]


class ExtractedRelation(BaseModel):
    source_name: str = Field(description="Source entity name")
    target_name: str = Field(description="Target entity name")
    relation_type: RelationTypeLiteral = Field(description="Relation type from allowed enum")
    description: str | None = Field(default=None, description="Optional short rationale")
    evidence_quote: str | None = Field(
        default=None,
        description="Verbatim quote from the source text supporting this relation; null if none",
    )


class ExtractedEntity(BaseModel):
    name: str = Field(description="Canonical display name")
    entity_type: EntityTypeLiteral = Field(description="Entity type from allowed enum")
    description: str | None = Field(default=None, description="Short grounded definition")
    aliases: list[str] = Field(
        default_factory=list,
        description="Alternate names / synonyms for this entity",
    )
    domain: str | None = Field(
        default=None,
        description="Optional domain label, e.g. Computer Networking",
    )
    evidence_quote: str | None = Field(
        default=None,
        description="Verbatim quote from the source text supporting this entity; null if none",
    )


class BookKnowledgeGraph(BaseModel):
    """Root extraction model for a technical / textbook corpus."""

    title: str = Field(description="Book or document title")
    entities: list[ExtractedEntity] = Field(
        default_factory=list,
        description="Important knowledge entities found in the document",
    )
    relations: list[ExtractedRelation] = Field(
        default_factory=list,
        description="Typed relations between extracted entities",
    )


class BookEntitiesOnly(BaseModel):
    """Phase-1 entity extraction."""

    title: str = Field(default="", description="Book or document title")
    entities: list[ExtractedEntity] = Field(default_factory=list)


class BookRelationsOnly(BaseModel):
    """Phase-2 relation extraction over a fixed entity list."""

    relations: list[ExtractedRelation] = Field(default_factory=list)
