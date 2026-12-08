"""Bridge catalog + graph overview for TOPC."""

from __future__ import annotations

from collections import Counter
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.enums import BookStatus, GraphStatus
from backend.models.book import Book
from backend.models.chapter import Chapter
from backend.models.graph import Entity, EntityBook, KnowledgeUnit, Relation
from backend.schemas.bridge import (
    BridgeCatalogItem,
    BridgeCatalogOut,
    BridgeCoreEntity,
    BridgeOverviewEdge,
    BridgeOverviewOut,
    BridgeRelationTypeStat,
)
from backend.services.bridge_toc import get_bridge_toc
from backend.services.book_overview import build_block_driven_overview
from backend.services.document import DocumentNotFoundError, get_active_book


def list_bridge_catalog(db: Session) -> BridgeCatalogOut:
    books = list(
        db.scalars(
            select(Book)
            .where(
                Book.status == BookStatus.READY.value,
                Book.graph_status == GraphStatus.COMPLETED.value,
                Book.deleted_at.is_(None),
            )
            .order_by(Book.updated_at.desc())
        ).all()
    )
    items: list[BridgeCatalogItem] = []
    for b in books:
        entity_ids = list(
            db.scalars(select(EntityBook.entity_id).where(EntityBook.book_id == b.id)).all()
        )
        entity_count = len(entity_ids)
        relation_count = 0
        unit_count = 0
        if entity_ids:
            relation_count = (
                db.scalar(
                    select(func.count(Relation.id)).where(
                        Relation.source_id.in_(entity_ids),
                        Relation.target_id.in_(entity_ids),
                    )
                )
                or 0
            )
            unit_count = (
                db.scalar(
                    select(func.count(KnowledgeUnit.id)).where(
                        KnowledgeUnit.entity_id.in_(entity_ids)
                    )
                )
                or 0
            )
        items.append(
            BridgeCatalogItem(
                id=b.id,
                title=b.title,
                author=b.author,
                category=b.category,
                status=b.status,
                graph_status=b.graph_status,
                entity_count=entity_count,
                relation_count=int(relation_count),
                unit_count=int(unit_count),
                updated_at=b.updated_at,
            )
        )
    return BridgeCatalogOut(items=items, total=len(items))


def get_bridge_overview(
    db: Session,
    book_id: UUID,
    *,
    top_n: int = 24,
) -> BridgeOverviewOut:
    book = get_active_book(db, book_id)
    if book.graph_status != GraphStatus.COMPLETED.value:
        # Still allow overview if entities exist
        pass

    entity_ids = list(
        db.scalars(select(EntityBook.entity_id).where(EntityBook.book_id == book_id)).all()
    )
    entities = {
        e.id: e
        for e in db.scalars(select(Entity).where(Entity.id.in_(entity_ids or []))).all()
    } if entity_ids else {}

    degree: Counter[UUID] = Counter()
    rel_type_counts: Counter[str] = Counter()
    rels: list[Relation] = []
    if entity_ids:
        rels = list(
            db.scalars(
                select(Relation).where(
                    Relation.source_id.in_(entity_ids),
                    Relation.target_id.in_(entity_ids),
                )
            ).all()
        )
        for r in rels:
            degree[r.source_id] += 1
            degree[r.target_id] += 1
            rel_type_counts[r.relation_type] += 1

    ranked = sorted(
        entities.values(),
        key=lambda e: (
            -(degree.get(e.id, 0)),
            -(e.confidence or 0.0),
            e.name,
        ),
    )[:top_n]

    core = [
        BridgeCoreEntity(
            id=e.id,
            name=e.name,
            canonical_name=e.canonical_name,
            entity_type=e.entity_type,
            description=(e.description or "")[:240] or None,
            degree=degree.get(e.id, 0),
            confidence=e.confidence,
            has_evidence=e.has_evidence,
            aliases=list(e.aliases or [])[:8],
        )
        for e in ranked
    ]
    core_ids = {c.id for c in core}

    thumbnail: list[BridgeOverviewEdge] = []
    for r in rels:
        if r.source_id in core_ids and r.target_id in core_ids:
            thumbnail.append(
                BridgeOverviewEdge(
                    id=r.id,
                    source_id=r.source_id,
                    target_id=r.target_id,
                    source_name=entities[r.source_id].name if r.source_id in entities else None,
                    target_name=entities[r.target_id].name if r.target_id in entities else None,
                    relation_type=r.relation_type,
                )
            )
        if len(thumbnail) >= 40:
            break

    chapters = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.book_id == book_id)
            .order_by(Chapter.order_index.asc())
            .limit(40)
        ).all()
    )

    toc_out = get_bridge_toc(db, book_id, sample_n=5)

    meta = dict(getattr(book, "knowledge_meta", None) or {})
    stored = meta.get("overview") if isinstance(meta.get("overview"), dict) else {}
    summary = (stored.get("summary") or book.overview_summary or "").strip()
    content_scope = (stored.get("content_scope") or "").strip()
    goals = (stored.get("goals") or "").strip()

    # Only fall back to the block-driven scan when the stored overview is
    # incomplete. It runs a full block COUNT plus OFFSET sampling; computing it
    # unconditionally cost ~114ms per request on a 12k-block book for a value
    # that was then discarded.
    if not (summary and content_scope and goals):
        runtime = build_block_driven_overview(db, book=book)
        summary = summary or (runtime.get("summary") or "").strip()
        content_scope = content_scope or (runtime.get("content_scope") or "").strip()
        goals = goals or (runtime.get("goals") or "").strip()

    overview = {"summary": summary, "content_scope": content_scope, "goals": goals}
    has_overview = bool((overview.get("summary") or "").strip())
    return BridgeOverviewOut(
        book_id=book.id,
        title=book.title,
        overview_summary=(overview.get("summary") or None),
        content_scope=overview.get("content_scope"),
        goals=overview.get("goals"),
        core_entities=core,
        relation_type_stats=[
            BridgeRelationTypeStat(relation_type=k, count=v)
            for k, v in rel_type_counts.most_common(20)
        ],
        chapter_titles=[c.title for c in chapters],
        toc=toc_out.chapters,
        thumbnail_edges=thumbnail,
        stats={
            "entity_count": len(entity_ids),
            "relation_count": len(rels),
            "core_count": len(core),
            "total_chapters": toc_out.total_chapters,
            "chapters_with_knowledge": toc_out.chapters_with_knowledge,
            "has_overview": has_overview,
        },
    )


__all__ = ["DocumentNotFoundError", "list_bridge_catalog", "get_bridge_overview"]
