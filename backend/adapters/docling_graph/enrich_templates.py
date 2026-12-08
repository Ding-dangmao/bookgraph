"""Pydantic schemas for knowledge-unit enrichment."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

UnitTypeLiteral = Literal[
    "definition",
    "principle",
    "purpose",
    "parameter",
    "example",
    "common_mistake",
    "prerequisite_note",
]


class EnrichedUnit(BaseModel):
    unit_type: UnitTypeLiteral
    title: str | None = None
    content: str
    difficulty: str | None = Field(default=None, description="beginner|intermediate|advanced")
    grounded_in_source: bool = Field(
        default=False,
        description="True only if content is directly supported by provided evidence quotes",
    )


class PrerequisiteHint(BaseModel):
    target_name: str = Field(description="Name of a prerequisite entity to learn first")
    reason: str | None = None


class EntityEnrichment(BaseModel):
    knowledge_id: str | None = None
    units: list[EnrichedUnit] = Field(default_factory=list)
    prerequisites: list[PrerequisiteHint] = Field(default_factory=list)
