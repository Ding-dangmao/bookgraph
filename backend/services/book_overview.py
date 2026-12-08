"""Book-level overview: content scope + learning goals."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.models.book import Book
from backend.models.chapter import Chapter, DocumentBlock
from backend.models.summary import SectionSummary
from backend.services.summary_llm import extractive_fallback, utcnow_iso

logger = logging.getLogger(__name__)

_OVERVIEW_SYSTEM = (
    "你是教材编辑助手。根据书名、目录与章节/段组摘要，写这本书的总览。"
    "只依据给定材料，不发明书中未出现的主题；用中文。"
    "输出严格 JSON："
    '{"content_scope":"主要涉及内容（80-150字）",'
    '"goals":"目标方向/适用读者与学习目标（80-150字）",'
    '"summary":"一句话总览（40-80字）"}'
)


def _parse_overview_json(content: str) -> dict[str, str] | None:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    brace = text.find("{")
    end = text.rfind("}")
    if brace < 0 or end <= brace:
        return None
    try:
        raw = json.loads(text[brace : end + 1])
    except json.JSONDecodeError:
        return None
    scope = str(raw.get("content_scope") or "").strip()
    goals = str(raw.get("goals") or "").strip()
    summary = str(raw.get("summary") or "").strip()
    if not (scope or goals or summary):
        return None
    return {
        "content_scope": scope[:400],
        "goals": goals[:400],
        "summary": summary[:200],
    }


def _even_sample(rows: list[Any], n: int) -> list[Any]:
    """Evenly spaced sample across the full sequence (not the head)."""
    if n <= 0 or not rows:
        return []
    if len(rows) <= n:
        return list(rows)
    step = len(rows) / float(n)
    return [rows[min(len(rows) - 1, int(i * step))] for i in range(n)]


def _gather_context(db: Session, book: Book) -> str:
    chapters = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.book_id == book.id)
            .order_by(Chapter.order_index.asc())
            .limit(200)
        ).all()
    )
    titles = [
        f"{'  ' * max(0, (c.level or 1) - 1)}- {c.title}"
        for c in chapters
        if (c.title or "").strip() not in {"根目录", "全文", "目录"}
    ]

    # Primary: chapter-level (level 2) summaries already span the whole book after
    # the hierarchical reduce, so sampling by section no longer decides coverage.
    key_lines = [
        f"· {(c.title or '').strip()}: {(c.summary or '')[:300]}"
        for c in chapters
        if (c.level or 0) == 2 and (c.summary or "").strip()
    ]

    if not key_lines:
        # Fallback: section summaries sampled evenly across the entire book.
        all_sections = [
            s
            for s in db.scalars(
                select(SectionSummary)
                .outerjoin(Chapter, SectionSummary.chapter_id == Chapter.id)
                .where(SectionSummary.book_id == book.id)
                .order_by(
                    Chapter.order_index.asc().nullslast(),
                    SectionSummary.order_index.asc(),
                )
            ).all()
            if (s.summary or "").strip()
        ]
        key_lines = [
            f"· {s.heading_title or '段组'}: {(s.summary or '')[:160]}"
            for s in _even_sample(all_sections, 24)
        ]

    if not key_lines:
        # Last resort: body blocks sampled evenly instead of the first 40.
        total = int(
            db.scalar(
                select(func.count())
                .select_from(DocumentBlock)
                .where(
                    DocumentBlock.book_id == book.id,
                    DocumentBlock.content.is_not(None),
                )
            )
            or 0
        )
        step = max(1, total // 12) if total else 1
        offset = 0
        while offset < total and len(key_lines) < 12:
            block = db.scalars(
                select(DocumentBlock)
                .where(
                    DocumentBlock.book_id == book.id,
                    DocumentBlock.content.is_not(None),
                )
                .order_by(DocumentBlock.order_index.asc())
                .offset(offset)
                .limit(1)
            ).first()
            offset += step
            if block is None:
                continue
            t = re.sub(r"<[^>]+>", " ", block.content or "")
            t = re.sub(r"\s+", " ", t).strip()
            if len(t) >= 30:
                key_lines.append(f"· {t[:140]}")

    return "\n".join(
        [
            f"书名：{book.title}",
            f"作者：{book.author or '未知'}",
            f"分类：{book.category or '未分类'}",
            "目录：",
            "\n".join(titles[:60]) or "（无目录）",
            "章节/段组要点：",
            "\n".join(key_lines[:40]) or "（无摘要）",
        ]
    )


def build_block_driven_overview(
    db: Session,
    *,
    book: Book,
    chapter_ids: list[UUID] | None = None,
) -> dict[str, str]:
    """Deterministic overview from current block/chapter hang (no LLM call)."""
    chapter_filters = [Chapter.book_id == book.id]
    block_filters = [DocumentBlock.book_id == book.id, DocumentBlock.content.is_not(None)]
    if chapter_ids:
        from backend.services.document import block_belongs_to_chapters

        chapter_filters.append(Chapter.id.in_(chapter_ids))
        block_filters.append(block_belongs_to_chapters(chapter_ids))

    chapters = list(
        db.scalars(
            select(Chapter)
            .where(*chapter_filters)
            .order_by(Chapter.order_index.asc())
            .limit(200)
        ).all()
    )
    all_titles = [
        (c.title or "").strip()
        for c in chapters
        if (c.title or "").strip() and (c.title or "").strip() not in {"根目录", "目录", "全文"}
    ]
    chapter_titles = _even_sample(all_titles, 12)

    # Sample blocks across the whole book instead of the first page range.
    total_blocks = int(
        db.scalar(select(func.count()).select_from(DocumentBlock).where(*block_filters)) or 0
    )
    snippets: list[str] = []
    if total_blocks:
        step = max(1, total_blocks // 40)
        offset = 0
        while offset < total_blocks and len(snippets) < 8:
            block = db.scalars(
                select(DocumentBlock)
                .where(*block_filters)
                .order_by(DocumentBlock.order_index.asc())
                .offset(offset)
                .limit(1)
            ).first()
            offset += step
            if block is None:
                continue
            text = re.sub(r"<[^>]+>", " ", block.content or "")
            text = re.sub(r"\s+", " ", text).strip()
            if len(text) < 24:
                continue
            snippets.append(text[:90])

    chapter_part = "、".join(chapter_titles[:8]) if chapter_titles else "当前章节范围"
    sample_part = "；".join(snippets[:5]) if snippets else "（暂无足够文本块）"
    scope = f"围绕 {chapter_part} 展开，核心内容来自当前挂载的正文块：{sample_part}"
    goals = (
        "以当前块级内容为准进行学习与检索，优先建立概念结构、术语联系与可复用要点，"
        "并支持按章节范围快速定位。"
    )
    summary = f"基于当前块挂载生成的概览：覆盖 {chapter_part}。"
    return {
        "content_scope": scope[:400],
        "goals": goals[:400],
        "summary": summary[:200],
    }


def summarize_book_overview(
    db: Session,
    *,
    book_id: UUID,
    force: bool = False,
) -> dict[str, Any]:
    """Fill books.overview_summary + knowledge_meta.overview. Does not commit."""
    book = db.get(Book, book_id)
    if book is None:
        return {"error": "book not found"}

    meta = dict(book.knowledge_meta or {})
    existing = meta.get("overview") if isinstance(meta.get("overview"), dict) else {}
    if not force and (book.overview_summary or "").strip() and existing.get("content_scope"):
        return {"skipped": True, "overview": existing}

    context = _gather_context(db, book)
    parsed: dict[str, str] | None = None
    model_name: str | None = None
    origin = "llm"

    from backend.services.model_router import (
        chat_one_model,
        chat_with_failover,
    )
    from backend.services.summary_llm import _forced_model

    forced = _forced_model()
    settings = get_settings()
    # The 35B server has a 64k window; remote free models are far tighter.
    ctx_cap = 16000 if forced else 8000
    user_prompt = f"{context[:ctx_cap]}\n\n请输出 JSON。"
    messages = [
        {"role": "system", "content": _OVERVIEW_SYSTEM},
        {"role": "user", "content": user_prompt},
    ]

    attempts: list[str] = []
    for attempt in range(2):
        try:
            if forced:
                content = chat_one_model(
                    forced, messages, temperature=0.2, max_tokens=1200
                )
                used = forced
            else:
                content, used = chat_with_failover(
                    "summary", messages, temperature=0.2, max_tokens=900
                )
            candidate = _parse_overview_json(content)
            if candidate and (candidate.get("content_scope") or candidate.get("summary")):
                parsed = candidate
                model_name = used
                break
            attempts.append(f"attempt{attempt + 1}: unparsable JSON")
        except Exception as exc:  # noqa: BLE001
            attempts.append(f"attempt{attempt + 1}: {exc}")
            logger.warning(
                "book overview LLM attempt %s failed book=%s: %s", attempt + 1, book_id, exc
            )
            if forced:
                time.sleep(2)

    if not parsed and not forced:
        # Last resort before degrading to extractive: try the local 35B once.
        local_model = (
            f"llamacpp/{(settings.summary_local_model or 'qwen4-35b').strip()}"
        )
        try:
            content = chat_one_model(
                local_model, messages, temperature=0.2, max_tokens=1200
            )
            candidate = _parse_overview_json(content)
            if candidate:
                parsed, model_name = candidate, local_model
        except Exception as exc:  # noqa: BLE001
            attempts.append(f"local 35B: {exc}")
            logger.warning(
                "book overview local 35B failed book=%s: %s", book_id, exc
            )

    if not parsed:
        origin = "extractive"
        fallback = extractive_fallback(context, max_len=220)
        parsed = {
            "content_scope": fallback,
            "goals": f"围绕《{book.title}》建立结构化认知与可应用要点。",
            "summary": f"《{book.title}》内容总览（抽取式）。",
        }

    overview = {
        **parsed,
        "model": model_name,
        "origin": origin,
        "updated_at": utcnow_iso(),
    }
    if attempts:
        overview["attempts"] = attempts[-3:]
    book.overview_summary = (
        f"{overview.get('summary') or ''}\n"
        f"【内容】{overview.get('content_scope') or ''}\n"
        f"【目标】{overview.get('goals') or ''}"
    ).strip()[:2000]
    meta["overview"] = overview
    book.knowledge_meta = meta
    db.flush()
    return {"skipped": False, "overview": overview, "model": model_name}
