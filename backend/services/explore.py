"""Explore orchestration: intent + search + grounded answer assembly."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.book import Book
from backend.models.chapter import DocumentBlock
from backend.models.graph import Entity, Evidence, Relation
from backend.schemas.explore import (
    ExploreAnswerOut,
    ExploreGraphOut,
    ExploreImageOut,
    ExploreIn,
    ExploreIntentOut,
    ExploreKnowledgeItem,
    ExploreOut,
    ExploreQueryOut,
    ExploreRetrievalOut,
)
from backend.schemas.graph import (
    EntityDetailOut,
    EvidenceOut,
    KnowledgeUnitOut,
    RelationOut,
)
from backend.services.graph_query import _entity_out, _relation_out, get_entity_detail
from backend.services.knowledge_search import extract_terms, infer_focus, search_knowledge


def _evidence_out(db: Session, rows: list[Evidence]) -> list[EvidenceOut]:
    block_ids = [ev.block_id for ev in rows if ev.block_id is not None]
    blocks: dict[UUID, DocumentBlock] = {}
    if block_ids:
        blocks = {
            b.id: b
            for b in db.scalars(select(DocumentBlock).where(DocumentBlock.id.in_(block_ids))).all()
        }
    out: list[EvidenceOut] = []
    for ev in rows:
        block = blocks.get(ev.block_id) if ev.block_id else None
        out.append(
            EvidenceOut(
                id=ev.id,
                book_id=ev.book_id,
                chapter_id=ev.chapter_id or (block.chapter_id if block else None),
                block_id=ev.block_id,
                entity_id=ev.entity_id,
                relation_id=ev.relation_id,
                page_number=ev.page_number
                if ev.page_number is not None
                else (block.page_number if block else None),
                quote=ev.quote,
                source_type=ev.source_type,
                bbox=ev.bbox if ev.bbox is not None else (block.bbox if block else None),
                coord_system=ev.coord_system
                or (block.coord_system if block else None),
            )
        )
    return out


def _unit_outs(units) -> list[KnowledgeUnitOut]:
    return [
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


def _role_for(entity_id: UUID, seed_ids: list[UUID], relations: list[Relation]) -> str:
    if entity_id in seed_ids[:3]:
        return "core"
    # Heuristic: incoming DEPENDS_ON / REQUIRES style → upstream of seeds
    for r in relations:
        if r.target_id in seed_ids and r.source_id == entity_id:
            if r.relation_type in {"DEPENDS_ON", "PART_OF", "BELONGS_TO"}:
                return "upstream"
            return "related"
        if r.source_id in seed_ids and r.target_id == entity_id:
            if r.relation_type in {"USES", "IMPLEMENTS", "CALLS_BEFORE", "EXPLAINS"}:
                return "downstream"
            return "related"
    return "related"


def _build_answer(
    *,
    query: str,
    focus: str,
    seed_entities: list[Entity],
    units_by_entity: dict,
    evidence: list[Evidence],
    relations: list[Relation],
    entities: dict[UUID, Entity],
) -> ExploreAnswerOut:
    if not seed_entities:
        return ExploreAnswerOut(
            summary="知识库中未找到与该问题匹配的实体或原文。请换关键词，或缩小到已抽取图谱的教材。",
            bullets=[],
            grounded=True,
            status="empty",
        )

    bullets: list[str] = []
    # Prefer definition units from DB
    for e in seed_entities[:4]:
        units = units_by_entity.get(e.id) or []
        defs = [u for u in units if u.unit_type == "definition"]
        pick = defs[0] if defs else (units[0] if units else None)
        if pick and pick.content:
            bullets.append(f"{e.name}：{pick.content.strip()[:280]}")
        elif e.description:
            bullets.append(f"{e.name}：{e.description.strip()[:280]}")

    # Flow / comparison: surface real relation types between seeds
    if focus in {"flow", "comparison", "principle"} and len(seed_entities) >= 2:
        seed_set = {e.id for e in seed_entities[:6]}
        for r in relations:
            if r.source_id in seed_set and r.target_id in seed_set:
                sn = entities[r.source_id].name if r.source_id in entities else str(r.source_id)
                tn = entities[r.target_id].name if r.target_id in entities else str(r.target_id)
                bullets.append(f"关系 {sn} —{r.relation_type}→ {tn}")
                if len(bullets) >= 10:
                    break

    # Evidence quotes (real only)
    quoted = 0
    for ev in evidence:
        if not ev.quote:
            continue
        bullets.append(f"教材摘录：{ev.quote.strip()[:200]}")
        quoted += 1
        if quoted >= 3:
            break

    has_units_or_desc = any(
        (units_by_entity.get(e.id) or e.description) for e in seed_entities[:4]
    )
    has_evidence = any(ev.quote or ev.block_id for ev in evidence)

    if not bullets:
        names = "、".join(e.name for e in seed_entities[:5])
        return ExploreAnswerOut(
            summary=f"检索到相关实体（{names}），但缺少可用的知识单元与原文摘录，暂无法组织完整解释。",
            bullets=[],
            grounded=True,
            status="insufficient",
        )

    names = "、".join(e.name for e in seed_entities[:5])
    if focus == "comparison":
        summary = f"围绕「{query}」，检索到可对比实体：{names}。以下内容均来自知识库中的单元、描述或关系。"
    elif focus == "flow":
        summary = f"围绕「{query}」，检索到流程相关实体：{names}。调用顺序与关系以图谱边类型为准。"
    elif focus == "existence":
        summary = f"指定范围内可以找到相关知识点：{names}。"
    else:
        summary = f"围绕「{query}」，知识库匹配到：{names}。解释仅基于已检索到的知识单元、描述与证据。"

    status = "ok"
    if not has_evidence and not has_units_or_desc:
        status = "insufficient"
    elif not has_evidence or not has_units_or_desc:
        status = "partial"

    return ExploreAnswerOut(
        summary=summary,
        bullets=bullets[:12],
        grounded=True,
        status=status,
    )


def _related_questions(
    focus: str,
    seeds: list[Entity],
    relations: list[Relation],
    entities: dict[UUID, Entity],
) -> list[str]:
    qs: list[str] = []
    for e in seeds[:3]:
        qs.append(f"什么是{e.name}？")
    if len(seeds) >= 2:
        qs.append(f"{seeds[0].name}和{seeds[1].name}有什么关系？")
    for r in relations[:5]:
        if r.source_id in entities and r.target_id in entities:
            sn = entities[r.source_id].name
            tn = entities[r.target_id].name
            if r.relation_type == "CALLS_BEFORE":
                qs.append(f"为什么要先调用{sn}再调用{tn}？")
            elif r.relation_type == "CONTRASTS_WITH":
                qs.append(f"{sn}和{tn}有什么区别？")
    # dedupe
    seen: set[str] = set()
    out: list[str] = []
    for q in qs:
        if q not in seen:
            seen.add(q)
            out.append(q)
    return out[:6]


def explore(db: Session, payload: ExploreIn) -> ExploreOut:
    query = payload.query.strip()
    terms = extract_terms(query)
    focus = infer_focus(query)
    subject = " / ".join(terms[:4]) if terms else query[:40]

    intent = ExploreIntentOut(
        subject=subject,
        subjects=terms,
        focus=focus,  # type: ignore[arg-type]
        needs_evidence=True,
    )

    book_ids = list(payload.book_ids or [])
    book_scope_titles: list[str] = []
    if book_ids:
        books = list(db.scalars(select(Book).where(Book.id.in_(book_ids))).all())
        book_scope_titles = [b.title for b in books]

    opts = payload.options
    result = search_knowledge(
        db,
        query,
        book_ids=book_ids or None,
        expand=opts.expand_relations,
        max_hops=opts.max_hops,
        max_nodes=opts.max_nodes,
        include_evidence=opts.include_evidence,
    )

    hit_map = {h.entity_id: h for h in result.hits}
    seed_entities = [
        result.entities[eid] for eid in result.seed_ids if eid in result.entities
    ]

    knowledge: list[ExploreKnowledgeItem] = []
    # Seeds first
    ordered_ids = list(result.seed_ids) + [
        eid for eid in result.entity_ids if eid not in set(result.seed_ids)
    ]
    for eid in ordered_ids:
        ent = result.entities.get(eid)
        if ent is None:
            continue
        hit = hit_map.get(eid)
        reasons = hit.reasons if hit else ["relation_expand"]
        # flatten comma-joined reasons from merge
        flat: list[str] = []
        for r in reasons:
            flat.extend([p for p in r.split(",") if p])
        knowledge.append(
            ExploreKnowledgeItem(
                entity=_entity_out(ent),
                match_reasons=list(dict.fromkeys(flat)),
                score=hit.score if hit else 0.0,
                knowledge_units=_unit_outs(result.units_by_entity.get(eid) or []),
                role=_role_for(eid, result.seed_ids, result.relations),
            )
        )

    graph = ExploreGraphOut()
    if opts.include_graph:
        nodes = [_entity_out(result.entities[eid]) for eid in result.entity_ids if eid in result.entities]
        edges = [_relation_out(r, result.entities) for r in result.relations]
        # Attach verified learning deps as synthetic relation-like edges? Task says keep separate.
        # Expose only textbook relations in graph; FE can show deps from entity detail.
        graph = ExploreGraphOut(
            nodes=nodes,
            edges=edges,
            total_nodes=len(nodes),
            total_edges=len(edges),
        )

    evidence_out: list[EvidenceOut] = []
    if opts.include_evidence:
        # Prefer seed entity evidence first
        seed_set = set(result.seed_ids)
        ordered_ev = sorted(
            result.evidence,
            key=lambda ev: (0 if ev.entity_id in seed_set else 1, str(ev.id)),
        )
        evidence_out = _evidence_out(db, ordered_ev[:40])

    # Related figures: split question + entity/context terms → multi embed → RRF
    images_out: list[ExploreImageOut] = []
    image_modes: list[str] = []
    image_queries: list[str] = []
    if opts.include_images and int(getattr(opts, "image_limit", 6) or 0) > 0:
        try:
            from backend.services.image_search import search_images

            ctx: list[str] = list(terms[:6])
            for e in seed_entities[:6]:
                if e.name:
                    ctx.append(e.name)
            # Short evidence quotes as soft context (term-split inside search)
            for ev in result.evidence[:4]:
                if ev.quote and len(ev.quote.strip()) >= 4:
                    ctx.append(ev.quote.strip()[:80])

            img_res = search_images(
                db,
                query,
                book_ids=book_ids or None,
                limit=int(opts.image_limit or 6),
                context=ctx,
                split_query=True,
            )
            image_modes = list(img_res.get("modes") or [])
            image_queries = list(img_res.get("queries_used") or [])
            for raw in img_res.get("items") or []:
                if not isinstance(raw, dict):
                    continue
                vision = raw.get("vision") if isinstance(raw.get("vision"), dict) else {}
                images_out.append(
                    ExploreImageOut(
                        id=str(raw.get("id") or raw.get("block_id") or ""),
                        block_id=str(raw.get("block_id") or raw.get("id") or "") or None,
                        book_id=str(raw["book_id"]) if raw.get("book_id") else None,
                        book_title=(raw.get("book_title") or None),
                        chapter_id=str(raw["chapter_id"]) if raw.get("chapter_id") else None,
                        page_number=raw.get("page_number"),
                        caption=raw.get("caption") or raw.get("content"),
                        figure_id=raw.get("figure_id"),
                        figure_title=raw.get("figure_title"),
                        image_url=raw.get("image_url"),
                        available=bool(raw.get("available", True)),
                        score=float(raw.get("score") or 0.0),
                        vision_summary=raw.get("vision_summary")
                        or (vision.get("summary") if vision else None),
                        vision_object_identity=raw.get("object_identity")
                        or raw.get("vision_object_identity")
                        or (vision.get("object_identity") if vision else None),
                        vision_teaching_point=raw.get("teaching_point")
                        or raw.get("vision_teaching_point")
                        or (vision.get("teaching_point") if vision else None),
                    )
                )
        except Exception:
            images_out = []
            image_modes = []
            image_queries = []

    answer = _build_answer(
        query=query,
        focus=focus,
        seed_entities=seed_entities,
        units_by_entity=result.units_by_entity,
        evidence=result.evidence,
        relations=result.relations,
        entities=result.entities,
    )

    # Feed retrieved figures (+ knowledge bullets) to LLM for composed teaching answer
    if getattr(opts, "compose_with_llm", True) and answer.status != "empty":
        try:
            from backend.services.explore_compose import compose_answer_with_figures

            composed = compose_answer_with_figures(
                query=query,
                focus=focus,
                seed_names=[e.name for e in seed_entities if e.name],
                bullets=list(answer.bullets or []),
                images=images_out,
                base_status=answer.status,
            )
            if composed is not None:
                answer = composed
        except Exception:
            pass

    # Entity detail map for right panel (reuse get_entity_detail for seeds + selected)
    entities_payload: dict[str, EntityDetailOut] = {}
    for eid in result.seed_ids[:8]:
        try:
            entities_payload[str(eid)] = get_entity_detail(db, eid)
        except Exception:
            continue

    status = answer.status
    if not knowledge:
        status = "empty"

    modes = list(result.modes)
    if images_out:
        modes.append("related_images")
        for m in image_modes:
            tag = f"image_{m}" if not str(m).startswith("image_") else str(m)
            if tag not in modes:
                modes.append(tag)

    retrieval = ExploreRetrievalOut(
        modes=modes,
        entity_hits=len(result.entity_hit_ids),
        unit_hits=len(result.unit_hit_entity_ids),
        block_hits=result.block_hit_count,
        image_hits=len(images_out),
        image_queries=image_queries,
        expanded_nodes=len(result.entity_ids),
        evidence_count=len(evidence_out),
        book_scope=book_scope_titles,
    )

    return ExploreOut(
        query=ExploreQueryOut(original=query, intent=intent),
        status=status,
        answer=answer,
        knowledge=knowledge,
        graph=graph,
        evidence=evidence_out,
        images=images_out,
        related_questions=_related_questions(
            focus, seed_entities, result.relations, result.entities
        ),
        retrieval=retrieval,
        entities={k: v.model_dump(mode="json") for k, v in entities_payload.items()},
    )


__all__ = ["explore"]
