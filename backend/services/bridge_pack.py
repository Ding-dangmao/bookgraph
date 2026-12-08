"""Bulk knowledge pack export for TOPC prompt grounding."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.chapter import Chapter
from backend.models.graph import Entity, EntityBook, Evidence, KnowledgeUnit, Relation
from backend.models.summary import EntityTextSummary, SectionSummary
from backend.schemas.bridge import (
    KnowledgePackIn,
    KnowledgePackOut,
    PackCodeSnippet,
    PackEntity,
    PackEvidence,
    PackFigure,
    PackRelation,
    PackSectionSummary,
    PackUnit,
)
from backend.services.bridge_toc import (
    expand_chapter_subtree_ids,
    resolve_entity_ids_for_chapters,
)
from backend.services.code_preserve import collect_code_snippets
from backend.services.document import DocumentNotFoundError, get_active_book
from backend.services.book_overview import build_block_driven_overview


def build_knowledge_pack(
    db: Session,
    book_id: UUID,
    body: KnowledgePackIn,
) -> KnowledgePackOut:
    book = get_active_book(db, book_id)

    all_ids = list(
        db.scalars(select(EntityBook.entity_id).where(EntityBook.book_id == book_id)).all()
    )
    chapter_entity_ids: list[UUID] = []
    selected_chapters: list[dict] = []
    # Include subsection nodes under each selected TOC root (summaries / figures hang there).
    scope_chapter_ids: list[UUID] = (
        expand_chapter_subtree_ids(db, book_id, list(body.chapter_ids))
        if body.chapter_ids
        else []
    )
    if body.chapter_ids:
        chapter_entity_ids = resolve_entity_ids_for_chapters(db, book_id, body.chapter_ids)
        scope_rows = {
            c.id: c
            for c in db.scalars(
                select(Chapter).where(Chapter.id.in_(scope_chapter_ids or body.chapter_ids))
            ).all()
        }
        selected_set = {cid for cid in body.chapter_ids}
        # Selected roots first (preserve caller order), then descendant sections with summaries.
        selected_chapters = []
        for cid in body.chapter_ids:
            ch = scope_rows.get(cid)
            selected_chapters.append(
                {
                    "id": str(cid),
                    "title": (ch.title if ch else str(cid)),
                    "summary": ((ch.summary if ch else None) or None),
                }
            )
        for cid in scope_chapter_ids:
            if cid in selected_set:
                continue
            ch = scope_rows.get(cid)
            if ch is None:
                continue
            summary = (ch.summary or "").strip() or None
            if not summary:
                continue
            selected_chapters.append(
                {
                    "id": str(cid),
                    "title": ch.title,
                    "summary": summary,
                }
            )
        if body.selected_chapter_titles:
            # keep caller-provided titles when chapter row missing
            title_by_id = {c["id"]: c["title"] for c in selected_chapters}
            for i, cid in enumerate(body.chapter_ids):
                if i < len(body.selected_chapter_titles) and str(cid) in title_by_id:
                    selected_chapters[i]["title"] = body.selected_chapter_titles[i] or title_by_id[str(cid)]

    if body.chapter_ids:
        # Strict chapter mode: only entities linked to selected chapter page ranges
        focus = [eid for eid in body.focus_entity_ids if eid in set(all_ids)]
        chapter_focus = [eid for eid in chapter_entity_ids if eid in set(all_ids)]
        ordered_ids = list(dict.fromkeys(chapter_focus + focus))
    elif body.focus_entity_ids:
        focus = [eid for eid in body.focus_entity_ids if eid in set(all_ids)]
        rest = [eid for eid in all_ids if eid not in set(focus)]
        ordered_ids = focus + rest
    else:
        # Stable order by entity name
        entities_all = {
            e.id: e
            for e in db.scalars(select(Entity).where(Entity.id.in_(all_ids or []))).all()
        } if all_ids else {}
        ordered_ids = [
            e.id
            for e in sorted(entities_all.values(), key=lambda x: (x.entity_type, x.name))
        ]

    if body.max_entities is not None:
        ordered_ids = ordered_ids[: body.max_entities]

    total = len(ordered_ids)
    start = (body.page - 1) * body.page_size
    end = start + body.page_size
    page_ids = ordered_ids[start:end]
    has_more = end < total

    entities = {
        e.id: e
        for e in db.scalars(select(Entity).where(Entity.id.in_(page_ids or []))).all()
    } if page_ids else {}

    units_by: dict[UUID, list[KnowledgeUnit]] = {eid: [] for eid in page_ids}
    if page_ids:
        for u in db.scalars(
            select(KnowledgeUnit).where(KnowledgeUnit.entity_id.in_(page_ids))
        ).all():
            units_by.setdefault(u.entity_id, []).append(u)

    rels = []
    if page_ids:
        rels = list(
            db.scalars(
                select(Relation).where(
                    (Relation.source_id.in_(page_ids)) | (Relation.target_id.in_(page_ids))
                )
            ).all()
        )
    # Name map for relation endpoints (may include neighbors outside page)
    neighbor_ids = {r.source_id for r in rels} | {r.target_id for r in rels}
    name_map = {
        e.id: e.name
        for e in db.scalars(select(Entity).where(Entity.id.in_(neighbor_ids or []))).all()
    } if neighbor_ids else {}

    evidence_by: dict[UUID, list[Evidence]] = {eid: [] for eid in page_ids}
    if body.include_evidence and page_ids:
        for ev in db.scalars(
            select(Evidence).where(
                Evidence.entity_id.in_(page_ids),
                Evidence.book_id == book_id,
            )
        ).all():
            if ev.entity_id:
                evidence_by.setdefault(ev.entity_id, []).append(ev)

    text_summary_by: dict[UUID, str] = {}
    if page_ids:
        for ets in db.scalars(
            select(EntityTextSummary).where(
                EntityTextSummary.book_id == book_id,
                EntityTextSummary.entity_id.in_(page_ids),
            )
        ).all():
            if (ets.summary or "").strip():
                text_summary_by[ets.entity_id] = ets.summary.strip()

    # Section summaries for selected chapters + descendant sections
    section_rows: list[SectionSummary] = []
    if scope_chapter_ids:
        section_rows = list(
            db.scalars(
                select(SectionSummary)
                .where(
                    SectionSummary.book_id == book_id,
                    SectionSummary.chapter_id.in_(scope_chapter_ids),
                )
                .order_by(SectionSummary.order_index.asc())
                .limit(48)
            ).all()
        )
    elif not body.chapter_ids:
        section_rows = list(
            db.scalars(
                select(SectionSummary)
                .where(SectionSummary.book_id == book_id)
                .order_by(SectionSummary.order_index.asc())
                .limit(6)
            ).all()
        )

    pack_entities: list[PackEntity] = []
    for eid in page_ids:
        e = entities.get(eid)
        if e is None:
            continue
        entity_rels = [
            PackRelation(
                id=r.id,
                source_id=r.source_id,
                target_id=r.target_id,
                source_name=name_map.get(r.source_id),
                target_name=name_map.get(r.target_id),
                relation_type=r.relation_type,
                origin=getattr(r, "origin", None),
                description=(r.description or None),
            )
            for r in rels
            if r.source_id == eid or r.target_id == eid
        ][:20]

        units = [
            PackUnit(
                id=u.id,
                unit_type=u.unit_type,
                title=u.title,
                content=u.content[:800],
                origin=u.origin,
                confidence=u.confidence,
            )
            for u in (units_by.get(eid) or [])[: body.units_per_entity]
        ]

        ev_items = []
        if body.include_evidence:
            for ev in (evidence_by.get(eid) or [])[: body.evidence_per_entity]:
                ev_items.append(
                    PackEvidence(
                        id=ev.id,
                        quote=(ev.quote or "")[:400] or None,
                        page_number=ev.page_number,
                        block_id=ev.block_id,
                        chapter_id=ev.chapter_id,
                        source_type=ev.source_type,
                    )
                )

        pack_entities.append(
            PackEntity(
                id=e.id,
                name=e.name,
                canonical_name=e.canonical_name,
                entity_type=e.entity_type,
                description=(e.description or "")[:600] or None,
                aliases=list(e.aliases or [])[:12],
                domain=e.domain,
                origin=getattr(e, "origin", None),
                confidence=e.confidence,
                has_evidence=e.has_evidence,
                text_summary=text_summary_by.get(eid),
                units=units,
                relations=entity_rels,
                evidence=ev_items,
            )
        )

    pack_sections = [
        PackSectionSummary(
            id=s.id,
            chapter_id=s.chapter_id,
            heading_title=s.heading_title,
            summary=(s.summary or "")[:500],
            order_index=s.order_index or 0,
            page_start=s.page_start,
            page_end=s.page_end,
        )
        for s in section_rows
        if (s.summary or "").strip()
    ]

    code_snippets: list[PackCodeSnippet] = []
    if body.include_code_snippets and body.code_snippets_max > 0:
        near_block_ids = []
        if body.include_evidence:
            for items in evidence_by.values():
                for ev in items:
                    if ev.block_id:
                        near_block_ids.append(ev.block_id)
        raw_snips = collect_code_snippets(
            db,
            book_id,
            chapter_ids=list(scope_chapter_ids) if scope_chapter_ids else None,
            near_block_ids=near_block_ids or None,
            max_snippets=body.code_snippets_max,
            max_total_chars=body.code_snippets_max_chars,
        )
        code_snippets = [
            PackCodeSnippet(
                block_id=s["block_id"],
                chapter_id=s.get("chapter_id"),
                page_number=s.get("page_number"),
                language=s.get("language"),
                content=s["content"],
                order_index=int(s.get("order_index") or 0),
                promoted=s.get("promoted"),
            )
            for s in raw_snips
        ]

    images: list[PackFigure] = []
    understood_image_count = 0
    if body.include_images and body.images_max > 0:
        from backend.services.book_images import figures_for_tutorial

        raw_images = figures_for_tutorial(
            db,
            book_id,
            chapter_ids=list(scope_chapter_ids) if scope_chapter_ids else None,
            max_images=body.images_max,
            require_understood=True,
            resolve_storage=False,
        )
        from backend.services.book_images import _image_is_understood

        images = []
        for img in raw_images:
            if not (img.get("block_id") and img.get("image_url")) or img.get("vision_skipped"):
                continue
            # Hard gate: unparsed / unclear semantics never enter the pack.
            if not _image_is_understood(img):
                continue
            vision = img.get("vision") if isinstance(img.get("vision"), dict) else None
            meta_figure_id = None
            meta_figure_title = None
            # catalog may already flatten teaching fields via serialize
            if vision and isinstance(vision.get("context"), dict):
                meta_figure_id = vision["context"].get("figure_id")
                meta_figure_title = vision["context"].get("figure_title")
            understood_image_count += 1
            images.append(
                PackFigure(
                    block_id=UUID(str(img["block_id"])),
                    chapter_id=UUID(str(img["chapter_id"])) if img.get("chapter_id") else None,
                    page_number=img.get("page_number"),
                    caption=img.get("caption"),
                    figure_id=meta_figure_id or img.get("figure_id"),
                    figure_title=meta_figure_title or img.get("figure_title") or img.get("caption"),
                    image_url=str(img.get("image_url") or ""),
                    content=img.get("content"),
                    order_index=int(img.get("order_index") or 0),
                    available=bool(img.get("available", True)),
                    vision_summary=img.get("vision_summary"),
                    vision_keywords=list(img.get("vision_keywords") or []),
                    object_identity=img.get("object_identity")
                    or (vision.get("object_identity") if vision else None),
                    teaching_point=img.get("teaching_point")
                    or (vision.get("teaching_point") if vision else None),
                    suitable_contexts=list(
                        img.get("suitable_contexts")
                        or (vision.get("suitable_contexts") if vision else [])
                        or []
                    ),
                    prerequisite_concepts=list(
                        img.get("prerequisite_concepts")
                        or (vision.get("prerequisite_concepts") if vision else [])
                        or []
                    ),
                    placement_hint=img.get("placement_hint")
                    or (vision.get("placement_hint") if vision else None),
                    vision=vision,
                )
            )

    generated_at = datetime.now(timezone.utc)
    version_src = f"{book_id}:{total}:{body.page}:{body.page_size}:{generated_at.isoformat()}"
    pack_version = hashlib.sha256(version_src.encode()).hexdigest()[:16]

    meta = dict(getattr(book, "knowledge_meta", None) or {})
    stored = meta.get("overview") if isinstance(meta.get("overview"), dict) else {}
    runtime = build_block_driven_overview(
        db,
        book=book,
        chapter_ids=list(scope_chapter_ids) if scope_chapter_ids else None,
    )
    if body.chapter_ids:
        # Chapter-scoped requests must follow current block hang (incl. subsections).
        overview = runtime
    else:
        # Whole-book requests preserve original overview, fallback to runtime.
        overview = {
            "summary": (stored.get("summary") or book.overview_summary or runtime.get("summary") or ""),
            "content_scope": (stored.get("content_scope") or runtime.get("content_scope") or ""),
            "goals": (stored.get("goals") or runtime.get("goals") or ""),
        }
    has_overview = bool((overview.get("summary") or "").strip())
    parse_meta = meta.get("parse") if isinstance(meta.get("parse"), dict) else {}
    return KnowledgePackOut(
        book_id=book.id,
        title=book.title,
        overview_summary=(overview.get("summary") or None),
        content_scope=overview.get("content_scope"),
        goals=overview.get("goals"),
        page=body.page,
        page_size=body.page_size,
        total_entities=total,
        has_more=has_more,
        pack_version=pack_version,
        generated_at=generated_at,
        entities=pack_entities,
        selected_chapters=selected_chapters,
        section_summaries=pack_sections,
        code_snippets=code_snippets,
        images=images,
        stats={
            "entities_in_page": len(pack_entities),
            "focus_count": len(body.focus_entity_ids),
            "chapter_count": len(body.chapter_ids),
            "scope_chapter_count": len(scope_chapter_ids),
            "chapter_entity_count": len(chapter_entity_ids),
            "section_summary_count": len(pack_sections),
            "code_snippet_count": len(code_snippets),
            "image_count": len(images),
            "understood_image_count": understood_image_count,
            "include_evidence": body.include_evidence,
            "include_code_snippets": body.include_code_snippets,
            "include_images": body.include_images,
            "has_overview": has_overview,
            "parse_mode": parse_meta.get("parse_mode"),
            "parse_quality": parse_meta.get("parse_quality"),
        },
    )


__all__ = ["DocumentNotFoundError", "build_knowledge_pack"]
