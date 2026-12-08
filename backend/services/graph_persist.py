"""Persist Docling-Graph extraction results into PostgreSQL."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.core import minio_client
from backend.core.enums import (
    EvidenceSourceType,
    GraphStatus,
    KnowledgeOrigin,
    LearningDependencyType,
    RelationType,
    ReviewStatus,
)
from backend.models.chapter import DocumentBlock
from backend.models.graph import (
    Entity,
    EntityBook,
    Evidence,
    GraphRun,
    KnowledgeUnit,
    LearningDependency,
    Relation,
)


def _valid_block_ids(db: Session, book_id: UUID) -> dict[str, DocumentBlock]:
    blocks = list(
        db.scalars(select(DocumentBlock).where(DocumentBlock.book_id == book_id)).all()
    )
    return {str(b.id): b for b in blocks}


def clear_book_graph(db: Session, book_id: UUID) -> None:
    """Remove prior graph artifacts scoped to a book (via entity_books + evidence)."""
    entity_ids = list(
        db.scalars(select(EntityBook.entity_id).where(EntityBook.book_id == book_id)).all()
    )
    if entity_ids:
        db.execute(delete(LearningDependency).where(LearningDependency.book_id == book_id))
        db.execute(delete(KnowledgeUnit).where(KnowledgeUnit.entity_id.in_(entity_ids)))
        db.execute(
            delete(Relation).where(
                (Relation.source_id.in_(entity_ids)) | (Relation.target_id.in_(entity_ids))
            )
        )
        db.execute(delete(Evidence).where(Evidence.book_id == book_id))
        db.execute(delete(EntityBook).where(EntityBook.book_id == book_id))
        for eid in entity_ids:
            still_linked = db.scalar(
                select(EntityBook.entity_id).where(EntityBook.entity_id == eid).limit(1)
            )
            if still_linked is None:
                db.execute(delete(Entity).where(Entity.id == eid))
    else:
        db.execute(delete(LearningDependency).where(LearningDependency.book_id == book_id))
        db.execute(delete(Evidence).where(Evidence.book_id == book_id))


def clear_book_relations(db: Session, book_id: UUID) -> None:
    """Remove only relations (+ relation evidence) for a book; keep entities/units."""
    entity_ids = list(
        db.scalars(select(EntityBook.entity_id).where(EntityBook.book_id == book_id)).all()
    )
    if not entity_ids:
        return
    rel_ids = list(
        db.scalars(
            select(Relation.id).where(
                (Relation.source_id.in_(entity_ids)) | (Relation.target_id.in_(entity_ids))
            )
        ).all()
    )
    if rel_ids:
        db.execute(delete(Evidence).where(Evidence.relation_id.in_(rel_ids)))
        db.execute(delete(Relation).where(Relation.id.in_(rel_ids)))
    # Graph-inferred teaching edges from a prior full extract (not enrich units)
    db.execute(
        delete(LearningDependency).where(
            LearningDependency.book_id == book_id,
            LearningDependency.dependency_type == LearningDependencyType.REQUIRES_BEFORE.value,
            LearningDependency.origin == KnowledgeOrigin.GRAPH_INFERRED.value,
        )
    )


def store_graph_artifact(
    *,
    book_id: UUID,
    graph_run_id: UUID,
    payload: dict[str, Any],
) -> str:
    key = f"graphs/{book_id}/{graph_run_id}/extract.json"
    body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    minio_client.put_bytes(key, body, content_type="application/json")
    return key


def _relation_origin(relation_type: str, has_evidence: bool, confidence: float | None) -> str:
    if relation_type == RelationType.REQUIRES_BEFORE.value:
        return KnowledgeOrigin.GRAPH_INFERRED.value
    if has_evidence:
        return KnowledgeOrigin.SOURCE_BASED.value
    if confidence is not None and confidence < 0.5:
        return KnowledgeOrigin.LLM_SUPPLEMENTED.value
    return KnowledgeOrigin.SOURCE_BASED.value


def persist_extraction(
    db: Session,
    *,
    book_id: UUID,
    extract_result: dict[str, Any],
    engine_version: str | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Replace book graph with new extraction result. Returns stats."""
    clear_book_graph(db, book_id)

    run = GraphRun(
        book_id=book_id,
        schema_version=str(extract_result.get("schema_version") or "v2"),
        status=GraphStatus.COMPLETED.value,
        engine_version=engine_version or extract_result.get("engine_version"),
        params={
            **(params or {}),
            "stages": {"extract": "done", "normalize": "done", "enrich": "pending"},
            "extract_meta": extract_result.get("meta") or {},
        },
    )
    db.add(run)
    db.flush()

    block_map = _valid_block_ids(db, book_id)
    entities_by_key: dict[str, Entity] = {}
    related_to_count = 0
    learning_dep_count = 0

    for node in extract_result.get("nodes") or []:
        key = node.get("key") or f"{node.get('canonical_name')}::{node.get('entity_type')}"
        if key in entities_by_key:
            existing = entities_by_key[key]
            # merge aliases
            aliases = list(existing.aliases or [])
            for a in node.get("aliases") or []:
                if a and a not in aliases:
                    aliases.append(a)
            existing.aliases = aliases
            if not existing.domain and node.get("domain"):
                existing.domain = node.get("domain")
            db.add(existing)
            continue
        has_quote = False
        entity = Entity(
            canonical_name=node.get("canonical_name") or str(node.get("name") or "").lower(),
            name=str(node.get("name") or "").strip() or "unnamed",
            entity_type=str(node.get("entity_type") or "Concept"),
            description=node.get("description"),
            confidence=node.get("confidence"),
            extraction_run_id=run.id,
            has_evidence=False,
            domain=node.get("domain"),
            aliases=list(node.get("aliases") or []),
            origin=KnowledgeOrigin.SOURCE_BASED.value if has_quote else KnowledgeOrigin.SOURCE_BASED.value,
            review_status=str(node.get("review_status") or ReviewStatus.PENDING.value),
            schema_version="v2",
        )
        db.add(entity)
        db.flush()
        db.add(EntityBook(entity_id=entity.id, book_id=book_id))
        entities_by_key[key] = entity

    relation_rows: list[tuple[Relation, dict[str, Any]]] = []
    for edge in extract_result.get("edges") or []:
        src = entities_by_key.get(edge.get("source_key"))
        tgt = entities_by_key.get(edge.get("target_key"))
        if src is None or tgt is None or src.id == tgt.id:
            continue
        relation_type = str(edge.get("relation_type") or RelationType.RELATED_TO.value).upper()
        if relation_type == RelationType.RELATED_TO.value:
            related_to_count += 1

        # Teaching deps go to learning_dependencies, not textbook relations
        if relation_type == RelationType.REQUIRES_BEFORE.value:
            dep = LearningDependency(
                source_entity_id=src.id,
                target_entity_id=tgt.id,
                dependency_type=LearningDependencyType.REQUIRES_BEFORE.value,
                origin=KnowledgeOrigin.GRAPH_INFERRED.value,
                review_status=ReviewStatus.PENDING.value,
                confidence=edge.get("confidence"),
                description=edge.get("description"),
                book_id=book_id,
                extraction_run_id=run.id,
            )
            db.add(dep)
            learning_dep_count += 1
            continue

        conf = edge.get("confidence")
        rel = Relation(
            source_id=src.id,
            target_id=tgt.id,
            relation_type=relation_type,
            description=edge.get("description"),
            confidence=conf,
            extraction_run_id=run.id,
            has_evidence=False,
            origin=_relation_origin(relation_type, False, conf),
            review_status=ReviewStatus.PENDING.value,
        )
        db.add(rel)
        db.flush()
        relation_rows.append((rel, edge))

    evidence_count = 0
    for prov in extract_result.get("provenance") or []:
        quote = (prov.get("quote") or "").strip()
        if not quote:
            continue  # never fabricate

        block_id_raw = prov.get("block_id")
        block = block_map.get(str(block_id_raw)) if block_id_raw else None
        if block is None and quote:
            import re as _re

            def _compact(s: str) -> str:
                s = (
                    (s or "")
                    .lower()
                    .replace("\u201c", '"')
                    .replace("\u201d", '"')
                    .replace("\u2018", "'")
                    .replace("\u2019", "'")
                )
                return _re.sub(r"\s+", "", s)

            lowered = quote.lower()
            compact_q = _compact(quote)
            for _bid, blk in block_map.items():
                content = (blk.content or "").lower()
                compact_c = _compact(blk.content or "")
                hit = False
                for n in (120, 80, 60, 40, 24):
                    pref = lowered[:n]
                    if len(pref) >= 12 and pref in content:
                        hit = True
                        break
                if not hit and len(compact_q) >= 12:
                    pref_c = compact_q[:80] if len(compact_q) > 80 else compact_q
                    if pref_c in compact_c:
                        hit = True
                if hit:
                    block = blk
                    break

        entity = None
        relation = None
        if prov.get("node_key"):
            entity = entities_by_key.get(prov["node_key"])
        if prov.get("source_key") and prov.get("target_key"):
            for rel, edge in relation_rows:
                if (
                    edge.get("source_key") == prov.get("source_key")
                    and edge.get("target_key") == prov.get("target_key")
                    and edge.get("relation_type") == prov.get("relation_type")
                ):
                    relation = rel
                    break

        if entity is None and relation is None:
            continue

        source_type = EvidenceSourceType.BLOCK_QUOTE.value
        if prov.get("bbox"):
            source_type = EvidenceSourceType.PDF_BBOX.value

        ev = Evidence(
            book_id=book_id,
            chapter_id=block.chapter_id if block else None,
            block_id=block.id if block else None,
            entity_id=entity.id if entity else None,
            relation_id=relation.id if relation else None,
            page_number=prov.get("page_number") or (block.page_number if block else None),
            quote=quote[:4000],
            bbox=prov.get("bbox"),
            coord_system=prov.get("coord_system"),
            source_type=source_type,
            graph_run_id=run.id,
        )
        db.add(ev)
        evidence_count += 1
        if entity is not None:
            entity.has_evidence = True
            entity.origin = KnowledgeOrigin.SOURCE_BASED.value
            db.add(entity)
        if relation is not None:
            relation.has_evidence = True
            relation.origin = KnowledgeOrigin.SOURCE_BASED.value
            db.add(relation)

    artifact_key = None
    try:
        store_payload = {
            k: v for k, v in extract_result.items() if k != "raw_export"
        }
        store_payload["raw_export_meta"] = {
            "has_raw": bool(extract_result.get("raw_export")),
        }
        artifact_key = store_graph_artifact(
            book_id=book_id,
            graph_run_id=run.id,
            payload=store_payload,
        )
        run.params = {
            **(run.params or {}),
            "artifact_key": artifact_key,
            "related_to_count": related_to_count,
            "related_to_ratio": (related_to_count / len(relation_rows)) if relation_rows else 0.0,
        }
        db.add(run)
    except Exception as exc:  # noqa: BLE001
        run.params = {**(run.params or {}), "artifact_error": str(exc)[:500]}
        db.add(run)

    db.flush()
    return {
        "graph_run_id": str(run.id),
        "entities": len(entities_by_key),
        "relations": len(relation_rows),
        "learning_dependencies": learning_dep_count,
        "evidence": evidence_count,
        "related_to_count": related_to_count,
        "artifact_key": artifact_key,
    }


def persist_relations_only(
    db: Session,
    *,
    book_id: UUID,
    extract_result: dict[str, Any],
    engine_version: str | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Replace relations for an existing book graph; keep entities / units / entity evidence."""
    clear_book_relations(db, book_id)

    run = GraphRun(
        book_id=book_id,
        schema_version=str(extract_result.get("schema_version") or "v2"),
        status=GraphStatus.COMPLETED.value,
        engine_version=engine_version or extract_result.get("engine_version"),
        params={
            **(params or {}),
            "mode": "relations_only",
            "stages": {"extract": "relations_only", "normalize": "done", "enrich": "skipped"},
            "extract_meta": extract_result.get("meta") or {},
        },
    )
    db.add(run)
    db.flush()

    # Map extract node keys → existing DB entities (by canonical_name + entity_type, then name).
    linked = list(
        db.scalars(
            select(Entity)
            .join(EntityBook, EntityBook.entity_id == Entity.id)
            .where(EntityBook.book_id == book_id)
        ).all()
    )
    by_type_canon: dict[tuple[str, str], Entity] = {}
    by_canon: dict[str, Entity] = {}
    by_name: dict[str, Entity] = {}
    for ent in linked:
        by_type_canon[(ent.entity_type, ent.canonical_name)] = ent
        by_canon[ent.canonical_name] = ent
        by_name[ent.name.strip().lower()] = ent
        for alias in ent.aliases or []:
            a = str(alias).strip().lower()
            if a:
                by_name[a] = ent

    entities_by_key: dict[str, Entity] = {}
    for node in extract_result.get("nodes") or []:
        key = node.get("key") or f"{node.get('canonical_name')}::{node.get('entity_type')}"
        et = str(node.get("entity_type") or "Concept")
        canon = str(node.get("canonical_name") or "").strip()
        name = str(node.get("name") or "").strip().lower()
        matched = by_type_canon.get((et, canon)) or by_canon.get(canon) or by_name.get(name)
        if matched is None:
            continue
        entities_by_key[str(key)] = matched
        matched.extraction_run_id = run.id
        db.add(matched)

    block_map = _valid_block_ids(db, book_id)
    relation_rows: list[tuple[Relation, dict[str, Any]]] = []
    related_to_count = 0
    learning_dep_count = 0

    for edge in extract_result.get("edges") or []:
        src = entities_by_key.get(edge.get("source_key"))
        tgt = entities_by_key.get(edge.get("target_key"))
        if src is None or tgt is None or src.id == tgt.id:
            continue
        relation_type = str(edge.get("relation_type") or RelationType.RELATED_TO.value).upper()
        if relation_type == RelationType.RELATED_TO.value:
            related_to_count += 1
        if relation_type == RelationType.REQUIRES_BEFORE.value:
            dep = LearningDependency(
                source_entity_id=src.id,
                target_entity_id=tgt.id,
                dependency_type=LearningDependencyType.REQUIRES_BEFORE.value,
                origin=KnowledgeOrigin.GRAPH_INFERRED.value,
                review_status=ReviewStatus.PENDING.value,
                confidence=edge.get("confidence"),
                description=edge.get("description"),
                book_id=book_id,
                extraction_run_id=run.id,
            )
            db.add(dep)
            learning_dep_count += 1
            continue

        conf = edge.get("confidence")
        rel = Relation(
            source_id=src.id,
            target_id=tgt.id,
            relation_type=relation_type,
            description=edge.get("description"),
            confidence=conf,
            extraction_run_id=run.id,
            has_evidence=False,
            origin=_relation_origin(relation_type, False, conf),
            review_status=ReviewStatus.PENDING.value,
        )
        db.add(rel)
        db.flush()
        relation_rows.append((rel, edge))

    evidence_count = 0
    for prov in extract_result.get("provenance") or []:
        # Relations-only: ignore entity-only provenance (entities already have evidence).
        if prov.get("node_key") and not (prov.get("source_key") and prov.get("target_key")):
            continue
        quote = (prov.get("quote") or "").strip()
        if not quote or not (prov.get("source_key") and prov.get("target_key")):
            continue

        block_id_raw = prov.get("block_id")
        block = block_map.get(str(block_id_raw)) if block_id_raw else None
        if block is None and quote:
            import re as _re

            def _compact(s: str) -> str:
                s = (
                    (s or "")
                    .lower()
                    .replace("\u201c", '"')
                    .replace("\u201d", '"')
                    .replace("\u2018", "'")
                    .replace("\u2019", "'")
                )
                return _re.sub(r"\s+", "", s)

            lowered = quote.lower()
            compact_q = _compact(quote)
            for _bid, blk in block_map.items():
                content = (blk.content or "").lower()
                compact_c = _compact(blk.content or "")
                hit = False
                for n in (120, 80, 60, 40, 24):
                    pref = lowered[:n]
                    if len(pref) >= 12 and pref in content:
                        hit = True
                        break
                if not hit and len(compact_q) >= 12:
                    pref_c = compact_q[:80] if len(compact_q) > 80 else compact_q
                    if pref_c in compact_c:
                        hit = True
                if hit:
                    block = blk
                    break

        relation = None
        for rel, edge in relation_rows:
            if (
                edge.get("source_key") == prov.get("source_key")
                and edge.get("target_key") == prov.get("target_key")
                and edge.get("relation_type") == prov.get("relation_type")
            ):
                relation = rel
                break
        if relation is None:
            continue

        source_type = EvidenceSourceType.BLOCK_QUOTE.value
        if prov.get("bbox"):
            source_type = EvidenceSourceType.PDF_BBOX.value
        ev = Evidence(
            book_id=book_id,
            chapter_id=block.chapter_id if block else None,
            block_id=block.id if block else None,
            entity_id=None,
            relation_id=relation.id,
            page_number=prov.get("page_number") or (block.page_number if block else None),
            quote=quote[:4000],
            bbox=prov.get("bbox"),
            coord_system=prov.get("coord_system"),
            source_type=source_type,
            graph_run_id=run.id,
        )
        db.add(ev)
        evidence_count += 1
        relation.has_evidence = True
        relation.origin = KnowledgeOrigin.SOURCE_BASED.value
        db.add(relation)

    artifact_key = None
    try:
        store_payload = {k: v for k, v in extract_result.items() if k != "raw_export"}
        store_payload["raw_export_meta"] = {"has_raw": bool(extract_result.get("raw_export"))}
        artifact_key = store_graph_artifact(
            book_id=book_id,
            graph_run_id=run.id,
            payload=store_payload,
        )
        run.params = {
            **(run.params or {}),
            "artifact_key": artifact_key,
            "related_to_count": related_to_count,
            "related_to_ratio": (related_to_count / len(relation_rows)) if relation_rows else 0.0,
        }
        db.add(run)
    except Exception as exc:  # noqa: BLE001
        run.params = {**(run.params or {}), "artifact_error": str(exc)[:500]}
        db.add(run)

    db.flush()
    return {
        "graph_run_id": str(run.id),
        "entities": len(linked),
        "entities_matched": len(entities_by_key),
        "relations": len(relation_rows),
        "learning_dependencies": learning_dep_count,
        "evidence": evidence_count,
        "related_to_count": related_to_count,
        "artifact_key": artifact_key,
        "mode": "relations_only",
    }
