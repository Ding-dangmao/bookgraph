"""TOPC bridge API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class BridgeCatalogItem(BaseModel):
    id: UUID
    title: str
    author: str | None = None
    category: str | None = None
    status: str
    graph_status: str
    entity_count: int = 0
    relation_count: int = 0
    unit_count: int = 0
    updated_at: datetime | None = None


class BridgeCatalogOut(BaseModel):
    items: list[BridgeCatalogItem] = Field(default_factory=list)
    total: int = 0


class BridgeCoreEntity(BaseModel):
    id: UUID
    name: str
    canonical_name: str
    entity_type: str
    description: str | None = None
    degree: int = 0
    confidence: float | None = None
    has_evidence: bool = False
    aliases: list[str] = Field(default_factory=list)


class BridgeRelationTypeStat(BaseModel):
    relation_type: str
    count: int


class BridgeOverviewEdge(BaseModel):
    id: UUID
    source_id: UUID
    target_id: UUID
    source_name: str | None = None
    target_name: str | None = None
    relation_type: str


class BridgeTocChapter(BaseModel):
    id: UUID
    title: str
    level: int = 1
    order_index: int = 0
    page_start: int | None = None
    page_end: int | None = None
    parent_id: UUID | None = None
    entity_count: int = 0
    block_count: int = 0
    summary: str | None = None
    sample_entities: list[dict[str, str]] = Field(default_factory=list)
    children: list["BridgeTocChapter"] = Field(default_factory=list)


class BridgeTocOut(BaseModel):
    book_id: UUID
    title: str
    chapters: list[BridgeTocChapter] = Field(default_factory=list)
    total_chapters: int = 0
    chapters_with_knowledge: int = 0
    stats: dict[str, Any] = Field(default_factory=dict)


class BridgeOverviewOut(BaseModel):
    book_id: UUID
    title: str
    overview_summary: str | None = None
    content_scope: str | None = None
    goals: str | None = None
    core_entities: list[BridgeCoreEntity] = Field(default_factory=list)
    relation_type_stats: list[BridgeRelationTypeStat] = Field(default_factory=list)
    chapter_titles: list[str] = Field(default_factory=list)
    toc: list[BridgeTocChapter] = Field(default_factory=list)
    thumbnail_edges: list[BridgeOverviewEdge] = Field(default_factory=list)
    stats: dict[str, Any] = Field(default_factory=dict)


class KnowledgePackIn(BaseModel):
    page: int = Field(default=1, ge=1, description="实体分页页码，从 1 开始")
    page_size: int = Field(default=50, ge=1, le=200, description="每页实体数")
    focus_entity_ids: list[UUID] = Field(
        default_factory=list, description="优先返回的实体 ID（置顶，不改变分页）"
    )
    chapter_ids: list[UUID] = Field(
        default_factory=list, description="只取这些章节下的实体；空表示全书"
    )
    selected_chapter_titles: list[str] = Field(
        default_factory=list, description="按章节标题过滤（与 chapter_ids 取并集）"
    )
    max_entities: int | None = Field(
        default=None, ge=1, le=5000, description="本次最多返回的实体数；null 表示不额外限制"
    )
    include_evidence: bool = Field(default=True, description="是否附带原文证据引用")
    evidence_per_entity: int = Field(
        default=3, ge=0, le=10, description="每个实体附带的最大证据条数"
    )
    units_per_entity: int = Field(
        default=6, ge=0, le=20, description="每个实体附带的最大知识单元条数"
    )
    include_code_snippets: bool = Field(
        default=True,
        description="附带原文代码块（教程类书籍需要，用于还原示例）",
    )
    code_snippets_max: int = Field(
        default=12, ge=0, le=40, description="最多附带多少个代码片段"
    )
    code_snippets_max_chars: int = Field(
        default=4000, ge=0, le=12000, description="单个代码片段的最大字符数"
    )
    include_images: bool = Field(
        default=True,
        description="附带章节插图目录（用于教程配图引用）",
    )
    images_max: int = Field(default=80, ge=0, le=200, description="最多附带多少张插图")


class PackUnit(BaseModel):
    id: UUID
    unit_type: str
    title: str | None = None
    content: str
    origin: str
    confidence: float | None = None


class PackEvidence(BaseModel):
    id: UUID
    quote: str | None = None
    page_number: int | None = None
    block_id: UUID | None = None
    chapter_id: UUID | None = None
    source_type: str | None = None


class PackRelation(BaseModel):
    id: UUID
    source_id: UUID
    target_id: UUID
    source_name: str | None = None
    target_name: str | None = None
    relation_type: str
    origin: str | None = None
    description: str | None = None


class PackEntity(BaseModel):
    id: UUID
    name: str
    canonical_name: str
    entity_type: str
    description: str | None = None
    aliases: list[str] = Field(default_factory=list)
    domain: str | None = None
    origin: str | None = None
    confidence: float | None = None
    has_evidence: bool = False
    text_summary: str | None = None
    units: list[PackUnit] = Field(default_factory=list)
    relations: list[PackRelation] = Field(default_factory=list)
    evidence: list[PackEvidence] = Field(default_factory=list)


class PackSectionSummary(BaseModel):
    id: UUID
    chapter_id: UUID | None = None
    heading_title: str | None = None
    summary: str
    order_index: int = 0
    page_start: int | None = None
    page_end: int | None = None


class PackCodeSnippet(BaseModel):
    block_id: UUID
    chapter_id: UUID | None = None
    page_number: int | None = None
    language: str | None = None
    content: str
    order_index: int = 0
    promoted: str | None = None


class PackFigure(BaseModel):
    block_id: UUID
    chapter_id: UUID | None = None
    page_number: int | None = None
    caption: str | None = None
    figure_id: str | None = None
    figure_title: str | None = None
    image_url: str
    content: str | None = None
    order_index: int = 0
    available: bool = True
    # Local VLM annotation (source_metadata.vision); optional until annotated.
    vision_summary: str | None = None
    vision_keywords: list[str] = Field(default_factory=list)
    object_identity: str | None = None
    teaching_point: str | None = None
    suitable_contexts: list[str] = Field(default_factory=list)
    prerequisite_concepts: list[str] = Field(default_factory=list)
    placement_hint: str | None = None
    vision: dict[str, Any] | None = None


class KnowledgePackOut(BaseModel):
    book_id: UUID
    title: str
    overview_summary: str | None = None
    content_scope: str | None = None
    goals: str | None = None
    page: int
    page_size: int
    total_entities: int
    has_more: bool
    pack_version: str
    generated_at: datetime
    entities: list[PackEntity] = Field(default_factory=list)
    selected_chapters: list[dict[str, Any]] = Field(default_factory=list)
    section_summaries: list[PackSectionSummary] = Field(default_factory=list)
    code_snippets: list[PackCodeSnippet] = Field(default_factory=list)
    images: list[PackFigure] = Field(default_factory=list)
    stats: dict[str, Any] = Field(default_factory=dict)


class BridgeRetrieveIn(BaseModel):
    query: str = Field(
        min_length=1, max_length=1000, description="自然语言检索问题"
    )
    include_graph: bool = Field(default=True, description="是否返回关系图谱子图")
    include_evidence: bool = Field(default=True, description="是否返回原文证据")
    expand_relations: bool = Field(default=True, description="是否按关系扩展邻居节点")
    max_nodes: int = Field(
        default=40, ge=5, le=100, description="子图最大节点数"
    )
    include_code_snippets: bool = Field(
        default=True, description="是否附带相关代码块"
    )
    include_images: bool = Field(default=True, description="是否附带相关插图")
    images_max: int = Field(default=40, ge=0, le=200, description="插图上限")
    chapter_ids: list[UUID] = Field(
        default_factory=list, description="限定检索范围到这些章节；空表示全书"
    )
    # Extra LLM pass to compose a teaching answer. Callers that only need
    # structured grounding should leave this off (it dominates latency).
    compose_with_llm: bool = Field(
        default=False,
        description="是否额外调用 LLM 生成教学式回答；只取结构化依据时关闭（默认关，该项主导延迟）",
    )
    image_limit: int = Field(
        default=6, ge=0, le=16, description="最终答案中实际引用的插图数"
    )


class ResolveSkillsIn(BaseModel):
    skills: list[str] = Field(
        default_factory=list, min_length=1, max_length=40, description="待解析的技能名列表"
    )
    book_id: UUID | None = Field(default=None, description="限定在某本书内解析")
    limit_per_skill: int = Field(
        default=5, ge=1, le=20, description="每个技能返回的最大匹配实体数"
    )


class PrerequisiteAnalysisIn(BaseModel):
    entity_ids: list[UUID] = Field(
        default_factory=list, min_length=1, max_length=40, description="目标实体 ID"
    )
    max_depth: int = Field(
        default=2, ge=1, le=4, description="前置依赖向上追溯的最大层数"
    )


class KnowledgeCoverageIn(BaseModel):
    skills: list[str] = Field(
        default_factory=list, min_length=1, max_length=40, description="待评估覆盖度的技能"
    )
    book_id: UUID | None = Field(default=None, description="限定在某本书内评估")


BridgeTocChapter.model_rebuild()
