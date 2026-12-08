"""Bridge knowledge helpers for TOPC Learner DNA (no user data)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.core.enums import LearningDependencyType
from backend.models.graph import Entity, EntityBook, LearningDependency


def resolve_skills(
    db: Session,
    skills: list[str],
    *,
    book_id: UUID | None = None,
    limit_per_skill: int = 5,
) -> dict:
    """Map skill tags / names to BookGraph entities."""
    out: list[dict] = []
    for raw in skills:
        skill = (raw or "").strip()
        if not skill:
            continue
        q = select(Entity).where(
            or_(
                Entity.name.ilike(f"%{skill}%"),
                Entity.canonical_name.ilike(f"%{skill}%"),
            )
        )
        if book_id:
            q = (
                q.join(EntityBook, EntityBook.entity_id == Entity.id)
                .where(EntityBook.book_id == book_id)
            )
        rows = list(db.scalars(q.order_by(Entity.confidence.desc().nullslast()).limit(limit_per_skill)).all())
        out.append(
            {
                "skill": skill,
                "entities": [
                    {
                        "id": str(e.id),
                        "name": e.name,
                        "canonical_name": e.canonical_name,
                        "entity_type": e.entity_type,
                        "confidence": e.confidence,
                    }
                    for e in rows
                ],
            }
        )
    return {"skills": out}


def prerequisite_analysis(
    db: Session,
    entity_ids: list[UUID],
    *,
    max_depth: int = 2,
) -> dict:
    """Return REQUIRES_BEFORE / RECOMMENDED_BEFORE / related edges for entities."""
    if not entity_ids:
        return {"nodes": [], "requires_before": [], "recommended_before": [], "related": []}

    entities = list(
        db.scalars(select(Entity).where(Entity.id.in_(entity_ids))).all()
    )
    nodes = [
        {
            "id": str(e.id),
            "name": e.name,
            "canonical_name": e.canonical_name,
            "entity_type": e.entity_type,
        }
        for e in entities
    ]

    deps = list(
        db.scalars(
            select(LearningDependency).where(
                or_(
                    LearningDependency.source_entity_id.in_(entity_ids),
                    LearningDependency.target_entity_id.in_(entity_ids),
                )
            )
        ).all()
    )

    requires_before: list[dict] = []
    recommended_before: list[dict] = []
    related: list[dict] = []

    for d in deps:
        edge = {
            "id": str(d.id),
            "source_entity_id": str(d.source_entity_id),
            "target_entity_id": str(d.target_entity_id),
            "dependency_type": d.dependency_type,
            "confidence": d.confidence,
            "description": d.description,
        }
        dtype = (d.dependency_type or "").upper()
        if dtype == LearningDependencyType.REQUIRES_BEFORE.value:
            requires_before.append(edge)
        elif dtype == LearningDependencyType.RECOMMENDED_BEFORE.value:
            recommended_before.append(edge)
        else:
            related.append(edge)

    # Shallow expansion of requires_before targets (depth 2)
    frontier = {UUID(e["target_entity_id"]) for e in requires_before}
    seen = set(entity_ids) | frontier
    depth = 1
    while depth < max_depth and frontier:
        more = list(
            db.scalars(
                select(LearningDependency).where(
                    LearningDependency.source_entity_id.in_(list(frontier)),
                    LearningDependency.dependency_type
                    == LearningDependencyType.REQUIRES_BEFORE.value,
                )
            ).all()
        )
        frontier = set()
        for d in more:
            edge = {
                "id": str(d.id),
                "source_entity_id": str(d.source_entity_id),
                "target_entity_id": str(d.target_entity_id),
                "dependency_type": d.dependency_type,
                "confidence": d.confidence,
                "description": d.description,
            }
            requires_before.append(edge)
            tid = d.target_entity_id
            if tid not in seen:
                seen.add(tid)
                frontier.add(tid)
        depth += 1

    extra_ids = [i for i in seen if i not in set(entity_ids)]
    if extra_ids:
        extras = list(db.scalars(select(Entity).where(Entity.id.in_(extra_ids))).all())
        nodes.extend(
            {
                "id": str(e.id),
                "name": e.name,
                "canonical_name": e.canonical_name,
                "entity_type": e.entity_type,
            }
            for e in extras
        )

    return {
        "nodes": nodes,
        "requires_before": requires_before,
        "recommended_before": recommended_before,
        "related": related,
        "max_depth": max_depth,
    }


def knowledge_coverage(
    db: Session,
    skills: list[str],
    *,
    book_id: UUID | None = None,
) -> dict:
    """Judge whether target skills appear as entities in (optional) book corpus."""
    resolved = resolve_skills(db, skills, book_id=book_id, limit_per_skill=3)
    covered = []
    missing = []
    for item in resolved["skills"]:
        if item["entities"]:
            covered.append(item)
        else:
            missing.append(item["skill"])
    total = max(len(skills), 1)
    return {
        "book_id": str(book_id) if book_id else None,
        "coverage_ratio": round(len(covered) / total, 3),
        "covered": covered,
        "missing": missing,
    }


__all__ = ["resolve_skills", "prerequisite_analysis", "knowledge_coverage"]
