"""Explore / knowledge search API schemas."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from backend.schemas.graph import (
    EntityOut,
    EvidenceOut,
    KnowledgeUnitOut,
    RelationOut,
)


class ExploreOptions(BaseModel):
    include_graph: bool = Field(default=True, description="是否返回关系图谱")
    include_evidence: bool = Field(default=True, description="是否返回原文证据")
    expand_relations: bool = Field(default=True, description="是否按关系扩展邻居实体")
    max_hops: int = Field(default=2, ge=0, le=2, description="图谱扩展跳数")
    max_nodes: int = Field(default=40, ge=5, le=100, description="图谱最大节点数")
    include_images: bool = Field(default=True, description="是否做插图检索")
    compose_with_llm: bool = Field(
        default=True, description="是否用 LLM 组织回答（关闭则用模板拼装）"
    )
    image_limit: int = Field(default=6, ge=0, le=16, description="返回插图上限")


class ExploreIn(BaseModel):
    query: str = Field(min_length=1, max_length=1000, description="自然语言问题")
    book_ids: list[UUID] = Field(
        default_factory=list, description="限定范围到这些书；空表示全部"
    )
    options: ExploreOptions = Field(
        default_factory=ExploreOptions, description="检索与生成开关"
    )


class ExploreIntentOut(BaseModel):
    subject: str = Field(description="主提问对象")
    subjects: list[str] = Field(default_factory=list, description="涉及的其它对象")
    focus: Literal["definition", "principle", "comparison", "flow", "existence", "general"] = (
        "general"
    )
    needs_evidence: bool = True


class ExploreQueryOut(BaseModel):
    original: str = Field(description="原始问题")
    intent: ExploreIntentOut = Field(description="解析出的提问意图")


class ExploreAnswerOut(BaseModel):
    summary: str = Field(description="答案正文")
    bullets: list[str] = Field(default_factory=list, description="要点列表")
    grounded: bool = Field(default=True, description="是否完全基于书中内容")
    status: Literal["ok", "partial", "insufficient", "empty"] = "ok"
    composed_by: Literal["template", "llm"] = "template"
    figure_refs: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Cited / attached figures for the composed answer ([图N])",
    )


class ExploreKnowledgeItem(BaseModel):
    entity: EntityOut
    match_reasons: list[str] = Field(default_factory=list)
    score: float = 0.0
    knowledge_units: list[KnowledgeUnitOut] = Field(default_factory=list)
    role: str | None = None  # core | related | upstream | downstream


class ExploreGraphOut(BaseModel):
    nodes: list[EntityOut] = Field(default_factory=list)
    edges: list[RelationOut] = Field(default_factory=list)
    total_nodes: int = 0
    total_edges: int = 0


class ExploreRetrievalOut(BaseModel):
    modes: list[str] = Field(default_factory=list)
    entity_hits: int = 0
    unit_hits: int = 0
    block_hits: int = 0
    image_hits: int = 0
    image_queries: list[str] = Field(default_factory=list)
    expanded_nodes: int = 0
    evidence_count: int = 0
    book_scope: list[str] = Field(default_factory=list)


class ExploreImageOut(BaseModel):
    """Related textbook figure from hybrid image search."""

    id: str
    block_id: str | None = None
    book_id: str | None = None
    book_title: str | None = None
    chapter_id: str | None = None
    page_number: int | None = None
    caption: str | None = None
    figure_id: str | None = None
    figure_title: str | None = None
    image_url: str | None = None
    available: bool = True
    score: float = 0.0
    vision_summary: str | None = None
    vision_object_identity: str | None = None
    vision_teaching_point: str | None = None


class ExploreOut(BaseModel):
    query: ExploreQueryOut = Field(description="解析后的查询与意图")
    status: Literal["ok", "partial", "insufficient", "empty"] = "empty"
    answer: ExploreAnswerOut | None = Field(default=None, description="组织好的回答")
    knowledge: list[ExploreKnowledgeItem] = Field(
        default_factory=list, description="命中的知识点（实体 + 知识单元）"
    )
    graph: ExploreGraphOut = Field(default_factory=ExploreGraphOut, description="关系子图")
    evidence: list[EvidenceOut] = Field(default_factory=list, description="原文证据")
    images: list[ExploreImageOut] = Field(default_factory=list, description="相关插图")
    related_questions: list[str] = Field(default_factory=list, description="推荐追问")
    retrieval: ExploreRetrievalOut = Field(
        default_factory=ExploreRetrievalOut, description="检索过程统计（便于排查召回）"
    )
    entities: dict[str, Any] = Field(
        default_factory=dict,
        description="entity_id -> EntityDetail-like for right panel",
    )
