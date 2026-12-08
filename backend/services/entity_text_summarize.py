"""Per-entity original-text summaries from evidence + blocks."""

from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.chapter import DocumentBlock
from backend.models.graph import Entity, EntityBook, Evidence
from backend.models.summary import EntityTextSummary
from backend.services.summary_llm import (
    extractive_fallback,
    utcnow_iso,
)

logger = logging.getLogger(__name__)

_ENTITY_SYSTEM = (
    "你是教材编辑助手。根据「该知识点在原文中出现的段落」，写出忠实摘要。"
    "只概括原文如何讲述该节点，不发明定义或扩展理论；用中文。"
    "输出严格 JSON：{\"summary\":\"...\"}，摘要 120-250 字。"
)


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _collect_entity_body(
    db: Session,
    *,
    book_id: UUID,
    entity_id: UUID,
) -> tuple[str, int, int]:
    """Aggregate quotes + linked block texts. Returns (body, evidence_count, block_count)."""
    evidence = list(
        db.scalars(
            select(Evidence).where(
                Evidence.book_id == book_id,
                Evidence.entity_id == entity_id,
            )
        ).all()
    )
    if not evidence:
        return "", 0, 0

    block_ids = [ev.block_id for ev in evidence if ev.block_id]
    blocks: dict[UUID, DocumentBlock] = {}
    if block_ids:
        blocks = {
            b.id: b
            for b in db.scalars(
                select(DocumentBlock)
                .where(DocumentBlock.id.in_(block_ids))
                .order_by(DocumentBlock.order_index.asc())
            ).all()
        }

    # Expand to neighboring blocks in same chapter (±2) for thin evidence
    seed_blocks = list(blocks.values())
    neighbor_blocks: dict[UUID, DocumentBlock] = {}
    for b in seed_blocks:
        if b.chapter_id is None:
            continue
        siblings = list(
            db.scalars(
                select(DocumentBlock)
                .where(
                    DocumentBlock.book_id == book_id,
                    DocumentBlock.chapter_id == b.chapter_id,
                    DocumentBlock.order_index >= (b.order_index or 0) - 2,
                    DocumentBlock.order_index <= (b.order_index or 0) + 2,
                )
                .order_by(DocumentBlock.order_index.asc())
            ).all()
        )
        for s in siblings:
            if s.id not in blocks and s.id not in neighbor_blocks:
                neighbor_blocks[s.id] = s

    seen_text: set[str] = set()
    parts: list[str] = []
    for ev in evidence:
        q = (ev.quote or "").strip()
        if q and q not in seen_text:
            seen_text.add(q)
            parts.append(q)
        if ev.block_id and ev.block_id in blocks:
            c = (blocks[ev.block_id].content or "").strip()
            if c and c not in seen_text:
                seen_text.add(c)
                parts.append(c)

    for nb in neighbor_blocks.values():
        c = (nb.content or "").strip()
        if c and c not in seen_text and len(c) >= 20:
            seen_text.add(c)
            parts.append(c)

    body = "\n".join(parts).strip()
    return body, len(evidence), len(blocks) + len(neighbor_blocks)


def summarize_book_entity_texts(
    db: Session,
    *,
    book_id: UUID,
    force: bool = False,
    max_entities: int | None = None,
) -> dict[str, Any]:
    """Fill entity_text_summaries for entities linked to the book. Does not commit."""
    entity_ids = list(
        db.scalars(select(EntityBook.entity_id).where(EntityBook.book_id == book_id)).all()
    )
    if not entity_ids:
        return {"entities": 0, "created": 0, "skipped": 0, "fallback": 0}

    entities = {
        e.id: e
        for e in db.scalars(select(Entity).where(Entity.id.in_(entity_ids))).all()
    }
    existing = {
        row.entity_id: row
        for row in db.scalars(
            select(EntityTextSummary).where(EntityTextSummary.book_id == book_id)
        ).all()
    }

    # Prefer entities that have evidence in this book
    with_evidence: list[UUID] = []
    for eid in entity_ids:
        has = db.scalar(
            select(Evidence.id)
            .where(Evidence.book_id == book_id, Evidence.entity_id == eid)
            .limit(1)
        )
        if has:
            with_evidence.append(eid)

    targets = with_evidence or entity_ids
    if max_entities is not None:
        targets = targets[: max_entities]

    created = 0
    skipped = 0
    fallback = 0
    model_used: str | None = None

    pending: list[dict[str, Any]] = []
    for eid in targets:
        entity = entities.get(eid)
        if not entity:
            continue
        body, ev_count, block_count = _collect_entity_body(
            db, book_id=book_id, entity_id=eid
        )
        if len(body) < 20:
            skipped += 1
            continue
        text_hash = _hash_text(body)
        old = existing.get(eid)
        if (
            not force
            and old
            and old.source_text_hash == text_hash
            and (old.summary or "").strip()
        ):
            skipped += 1
            continue
        pending.append(
            {
                "eid": eid,
                "entity": entity,
                "body": body,
                "ev_count": ev_count,
                "block_count": block_count,
                "text_hash": text_hash,
                "old": old,
                "title": entity.name,
            }
        )

    if pending:
        from backend.services.summary_llm import clean_summary_text, map_summary_llm

        llm_results = map_summary_llm(pending, system=_ENTITY_SYSTEM)
        for job, (summary, model_name) in zip(pending, llm_results):
            model_used = model_name or model_used
            origin = "llm"
            if not summary:
                summary = extractive_fallback(job["body"])
                origin = "extractive"
                fallback += 1
            else:
                summary = clean_summary_text(summary, 800)
            meta = {
                "model": model_name,
                "origin": origin,
                "updated_at": utcnow_iso(),
                "char_count": len(job["body"]),
            }
            old = job["old"]
            if old:
                old.summary = summary[:800]
                old.evidence_count = job["ev_count"]
                old.block_count = job["block_count"]
                old.source_text_hash = job["text_hash"]
                old.summary_meta = meta
            else:
                db.add(
                    EntityTextSummary(
                        id=uuid.uuid4(),
                        entity_id=job["eid"],
                        book_id=book_id,
                        summary=summary[:800],
                        evidence_count=job["ev_count"],
                        block_count=job["block_count"],
                        source_text_hash=job["text_hash"],
                        summary_meta=meta,
                    )
                )
            created += 1

    db.flush()
    return {
        "entities": len(targets),
        "created": created,
        "skipped": skipped,
        "fallback": fallback,
        "model": model_used,
    }
