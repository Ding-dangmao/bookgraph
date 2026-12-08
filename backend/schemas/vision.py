"""Vision annotate API schemas."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class VisionAnnotateBookIn(BaseModel):
    tier: Literal["batch", "complex"] = "batch"
    force: bool = False
    limit: int = Field(200, ge=1, le=500)
    chapter_ids: list[UUID] = Field(default_factory=list)
    only_missing: bool = True
    async_mode: bool = True


class VisionAnnotateBlockIn(BaseModel):
    tier: Literal["batch", "complex"] = "batch"
    force: bool = False
    async_mode: bool = False
