"""Read APIs for entities / relations / evidence / knowledge units."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.enums import ReviewStatus
from backend.models.chapter import DocumentBlock
from backend.models.graph import (
    Entity,
    EntityBook,
    Evidence,
    KnowledgeUnit,
    LearningDependency,
    Relation,
)
from backend.schemas.graph import (
    EntityDetailOut,
    EntityListOut,
    EntityOut,
    EvidenceOut,
    GraphOut,
    KnowledgeUnitOut,
    LearningDependencyOut,
    RelationListOut,
    RelationOut,
)
from backend.services.document import DocumentNotFoundError, get_active_book


def _entity_out(entity: Entity) -> EntityOut:
    return EntityOut(
        id=entity.id,
        name=entity.name,
        canonical_name=entity.canonical_name,
        entity_type=entity.entity_type,
        description=entity.description,
        confidence=entity.confidence,
        has_evidence=entity.has_evidence,
        extraction_run_id=entity.extraction_run_id,
        domain=getattr(entity, "domain", None),
        aliases=list(getattr(entity, "aliases", None) or []),
        origin=getattr(entity, "origin", None) or "source_based",
        review_status=getattr(entity, "review_status", None) or "pending",
        schema_version=getattr(entity, "schema_version", None) or "v2",
    )


def _relation_out(r: Relation, entities: dict[UUID, Entity]) -> RelationOut:
    return RelationOut(
        id=r.id,
        source_id=r.source_id,
        target_id=r.target_id,
        source_name=entities[r.source_id].name if r.source_id in entities else None,
        target_name=entities[r.target_id].name if r.target_id in entities else None,
        relation_type=r.relation_type,
        description=r.description,
        confidence=r.confidence,
        has_evidence=r.has_evidence,
        origin=getattr(r, "origin", None) or "source_based",
        review_status=getattr(r, "review_status", None) or "pending",
    )


def list_book_entities(db: Session, book_id: UUID) -> EntityListOut:
    get_active_book(db, book_id)
    rows = list(
        db.scalars(
            select(Entity)
            .join(EntityBook, EntityBook.entity_id == Entity.id)
            .where(EntityBook.book_id == book_id)
            .order_by(Entity.entity_type.asc(), Entity.name.asc())
        ).all()
    )
    items = [_entity_out(e) for e in rows]
    return EntityListOut(book_id=book_id, items=items, total=len(items))


def list_book_relations(db: Session, book_id: UUID) -> RelationListOut:
    get_active_book(db, book_id)
    entity_ids = list(
        db.scalars(select(EntityBook.entity_id).where(EntityBook.book_id == book_id)).all()
    )
    if not entity_ids:
        return RelationListOut(book_id=book_id, items=[], total=0)

    rows = list(
        db.scalars(
            select(Relation)
            .where(
                Relation.source_id.in_(entity_ids),
                Relation.target_id.in_(entity_ids),
            )
            .order_by(Relation.relation_type.asc())
        ).all()
    )
    entities = {
        e.id: e
        for e in db.scalars(select(Entity).where(Entity.id.in_(entity_ids))).all()
    }
    items = [_relation_out(r, entities) for r in rows]
    return RelationListOut(book_id=book_id, items=items, total=len(items))


class EntityNotFoundError(LookupError):
    pass


class LearningDependencyNotFoundError(LookupError):
    pass


def _parse_csv(value: str | None) -> set[str]:
    if not value:
        return set()
    return {part.strip() for part in value.split(",") if part.strip()}


def get_book_graph(
    db: Session,
    book_id: UUID,
    *,
    q: str | None = None,
    entity_types: str | None = None,
    relation_types: str | None = None,
) -> GraphOut:
    entities = list_book_entities(db, book_id).items
    relations = list_book_relations(db, book_id).items

    type_filter = _parse_csv(entity_types)
    if type_filter:
        entities = [e for e in entities if e.entity_type in type_filter]

    query = (q or "").strip().lower()
    if query:
        entities = [
            e
            for e in entities
            if query in (e.name or "").lower()
            or query in (e.canonical_name or "").lower()
            or any(query in str(a).lower() for a in (e.aliases or []))
        ]

    node_ids = {e.id for e in entities}
    rel_filter = _parse_csv(relation_types)
    edges = [
        r
        for r in relations
        if r.source_id in node_ids
        and r.target_id in node_ids
        and (not rel_filter or r.relation_type in rel_filter)
        and r.review_status != ReviewStatus.REJECTED.value
    ]

    return GraphOut(
        book_id=book_id,
        nodes=entities,
        edges=edges,
        total_nodes=len(entities),
        total_edges=len(edges),
    )


def get_entity_detail(db: Session, entity_id: UUID) -> EntityDetailOut:
    entity = db.get(Entity, entity_id)
    if entity is None:
        raise EntityNotFoundError(f"entity {entity_id} not found")

    out_rels = list(
        db.scalars(select(Relation).where(Relation.source_id == entity_id)).all()
    )
    in_rels = list(
        db.scalars(select(Relation).where(Relation.target_id == entity_id)).all()
    )
    related_ids = {r.target_id for r in out_rels} | {r.source_id for r in in_rels}
    related = {
        e.id: e
        for e in db.scalars(select(Entity).where(Entity.id.in_(related_ids or {entity_id}))).all()
    }
    related[entity.id] = entity

    relations = [_relation_out(r, related) for r in (out_rels + in_rels)]

    evidence_rows = list(
        db.scalars(select(Evidence).where(Evidence.entity_id == entity_id)).all()
    )
    block_ids = [ev.block_id for ev in evidence_rows if ev.block_id is not None]
    blocks_by_id: dict[UUID, DocumentBlock] = {}
    if block_ids:
        blocks_by_id = {
            b.id: b
            for b in db.scalars(
                select(DocumentBlock).where(DocumentBlock.id.in_(block_ids))
            ).all()
        }

    evidence: list[EvidenceOut] = []
    for ev in evidence_rows:
        block = blocks_by_id.get(ev.block_id) if ev.block_id else None
        bbox = ev.bbox if ev.bbox is not None else (block.bbox if block else None)
        coord_system = ev.coord_system or (block.coord_system if block else None)
        page_number = ev.page_number
        if page_number is None and block is not None:
            page_number = block.page_number
        chapter_id = ev.chapter_id or (block.chapter_id if block else None)
        evidence.append(
            EvidenceOut(
                id=ev.id,
                book_id=ev.book_id,
                chapter_id=chapter_id,
                block_id=ev.block_id,
                entity_id=ev.entity_id,
                relation_id=ev.relation_id,
                page_number=page_number,
                quote=ev.quote,
                source_type=ev.source_type,
                bbox=bbox,
                coord_system=coord_system,
            )
        )

    units = list(
        db.scalars(
            select(KnowledgeUnit)
            .where(KnowledgeUnit.entity_id == entity_id)
            .order_by(KnowledgeUnit.unit_type.asc())
        ).all()
    )
    knowledge_units = [
        KnowledgeUnitOut(
            id=u.id,
            entity_id=u.entity_id,
            unit_type=u.unit_type,
            title=u.title,
            content=u.content,
            difficulty=u.difficulty,
            origin=u.origin,
            review_status=u.review_status,
            confidence=u.confidence,
        )
        for u in units
    ]

    deps = list(
        db.scalars(
            select(LearningDependency).where(
                (LearningDependency.source_entity_id == entity_id)
                | (LearningDependency.target_entity_id == entity_id)
            )
        ).all()
    )
    dep_ids = {d.source_entity_id for d in deps} | {d.target_entity_id for d in deps}
    dep_entities = {
        e.id: e
        for e in db.scalars(select(Entity).where(Entity.id.in_(dep_ids or {entity_id}))).all()
    }
    learning_dependencies = [
        LearningDependencyOut(
            id=d.id,
            source_entity_id=d.source_entity_id,
            target_entity_id=d.target_entity_id,
            source_name=dep_entities[d.source_entity_id].name
            if d.source_entity_id in dep_entities
            else None,
            target_name=dep_entities[d.target_entity_id].name
            if d.target_entity_id in dep_entities
            else None,
            dependency_type=d.dependency_type,
            origin=d.origin,
            review_status=d.review_status,
            confidence=d.confidence,
            description=d.description,
        )
        for d in deps
        if d.review_status != ReviewStatus.REJECTED.value
    ]

    base = _entity_out(entity)
    return EntityDetailOut(
        **base.model_dump(),
        relations=relations,
        evidence=evidence,
        knowledge_units=knowledge_units,
        learning_dependencies=learning_dependencies,
    )


def patch_entity_review(db: Session, entity_id: UUID, review_status: str) -> EntityOut:
    entity = db.get(Entity, entity_id)
    if entity is None:
        raise EntityNotFoundError(f"entity {entity_id} not found")
    entity.review_status = review_status
    if review_status == ReviewStatus.VERIFIED.value:
        entity.origin = "human_verified"
    db.add(entity)
    db.flush()
    return _entity_out(entity)


def patch_learning_dependency_review(
    db: Session, dep_id: UUID, review_status: str
) -> LearningDependencyOut:
    dep = db.get(LearningDependency, dep_id)
    if dep is None:
        raise LearningDependencyNotFoundError(f"learning dependency {dep_id} not found")
    dep.review_status = review_status
    if review_status == ReviewStatus.VERIFIED.value:
        dep.origin = "human_verified"
    db.add(dep)
    db.flush()
    src = db.get(Entity, dep.source_entity_id)
    tgt = db.get(Entity, dep.target_entity_id)
    return LearningDependencyOut(
        id=dep.id,
        source_entity_id=dep.source_entity_id,
        target_entity_id=dep.target_entity_id,
        source_name=src.name if src else None,
        target_name=tgt.name if tgt else None,
        dependency_type=dep.dependency_type,
        origin=dep.origin,
        review_status=dep.review_status,
        confidence=dep.confidence,
        description=dep.description,
    )


__all__ = [
    "DocumentNotFoundError",
    "EntityNotFoundError",
    "LearningDependencyNotFoundError",
    "get_book_graph",
    "get_entity_detail",
    "list_book_entities",
    "list_book_relations",
    "patch_entity_review",
    "patch_learning_dependency_review",
]
