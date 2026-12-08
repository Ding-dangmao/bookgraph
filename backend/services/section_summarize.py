"""Section (heading-window) paragraph summaries for grounding + search."""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.core.enums import BlockType
from backend.models.chapter import Chapter, DocumentBlock
from backend.models.summary import SectionSummary
from backend.services.summary_llm import (
    clean_summary_text,
    extractive_fallback,
    utcnow_iso,
)

logger = logging.getLogger(__name__)

_MIN_MERGE_CHARS = 800
_TARGET_MIN = 1200
_TARGET_MAX = 2800
# Hard caps to avoid LLM drift on long heading groups / dense pages
_MAX_WINDOW_CHARS = 2800
_MAX_WINDOW_BLOCKS = 12
_SKIP_TITLES = {"根目录", "全文", "目录"}

_SECTION_SYSTEM = (
    "你是教材编辑助手。根据给定段组正文，写出忠实摘要。"
    "只依据原文，不发明术语或结论；用中文。"
    "输出严格 JSON：{\"summary\":\"...\"}，摘要 120-250 字，"
    "标出本段组学习要点与教材目标。"
)


def _image_placeholder(block: DocumentBlock) -> str:
    """Caption-only note — figure ids must never leak into summaries."""
    from backend.services.book_images import caption_for_image_block

    caption = (caption_for_image_block(block) or "").strip()
    if caption:
        return f"（插图：{caption}）"
    return ""


def _block_text(block: DocumentBlock) -> str:
    btype = (block.block_type or "").lower()
    if btype == BlockType.IMAGE.value:
        return _image_placeholder(block)
    text = (block.content or "").strip()
    if not text:
        return ""
    if text.startswith("[图片]"):
        return _image_placeholder(block)
    if re.match(r"^\[.+\]\(#[^)]+\)$", text):
        return ""
    # Tables often arrive as HTML; strip tags for summarization input
    if btype == BlockType.TABLE.value or "<table" in text.lower():
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) < 20:
            return ""
    return text


def _is_heading(block: DocumentBlock) -> bool:
    return (block.block_type or "").lower() == BlockType.HEADING.value


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _emit_window(
    windows: list[dict[str, Any]],
    *,
    heading: str | None,
    parts: list[str],
    blocks: list[DocumentBlock],
) -> None:
    body = "\n".join(parts).strip()
    if len(body) < 40 or not blocks:
        return
    pages = [b.page_number for b in blocks if b.page_number is not None]
    windows.append(
        {
            "heading": heading,
            "body": body,
            "blocks": list(blocks),
            "chars": len(body),
            "page_start": min(pages) if pages else None,
            "page_end": max(pages) if pages else None,
        }
    )


def _split_parts_by_caps(
    heading: str | None,
    parts: list[str],
    blocks: list[DocumentBlock],
) -> list[dict[str, Any]]:
    """Force-split a long heading group by char / block caps to limit LLM context drift."""
    out: list[dict[str, Any]] = []
    if not parts or not blocks:
        return out
    # Keep parts aligned 1:1 with content blocks collected below.
    cur_parts: list[str] = []
    cur_blocks: list[DocumentBlock] = []
    cur_chars = 0
    n = min(len(parts), len(blocks))
    for i in range(n):
        part = parts[i]
        block = blocks[i]
        add = len(part) + 1
        would_chars = cur_chars + add
        would_blocks = len(cur_blocks) + 1
        if cur_blocks and (
            would_chars > _MAX_WINDOW_CHARS or would_blocks > _MAX_WINDOW_BLOCKS
        ):
            chunk_heading = heading if not out else f"{heading or '段组'}（续）"
            _emit_window(out, heading=chunk_heading, parts=cur_parts, blocks=cur_blocks)
            cur_parts, cur_blocks, cur_chars = [], [], 0
        cur_parts.append(part)
        cur_blocks.append(block)
        cur_chars += add
    if cur_blocks:
        chunk_heading = heading if not out else f"{heading or '段组'}（续）"
        _emit_window(out, heading=chunk_heading, parts=cur_parts, blocks=cur_blocks)
    return out


def _build_windows(blocks: list[DocumentBlock]) -> list[dict[str, Any]]:
    """Split chapter blocks into heading-aware windows capped by chars and block count."""
    raw_groups: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal current
        if current and current["parts"]:
            raw_groups.append(current)
        current = None

    for block in blocks:
        text = _block_text(block)
        if not text and not _is_heading(block):
            continue
        if _is_heading(block):
            flush()
            heading = text or (block.content or "").strip() or "未命名段组"
            current = {
                "heading": heading,
                "parts": [],
                "blocks": [],
                "chars": 0,
            }
            continue
        if current is None:
            current = {
                "heading": None,
                "parts": [],
                "blocks": [],
                "chars": 0,
            }
        current["parts"].append(text)
        current["blocks"].append(block)
        current["chars"] += len(text) + 1
        # Early cut inside a heading group when caps hit (avoid one huge group)
        if (
            current["chars"] >= _MAX_WINDOW_CHARS
            or len(current["blocks"]) >= _MAX_WINDOW_BLOCKS
        ):
            flush()
    flush()

    windows: list[dict[str, Any]] = []
    buf: dict[str, Any] | None = None

    def flush_buf() -> None:
        nonlocal buf
        if not buf or not buf["parts"]:
            buf = None
            return
        for win in _split_parts_by_caps(buf["heading"], buf["parts"], buf["blocks"]):
            windows.append(win)
        buf = None

    for g in raw_groups:
        # Oversized single groups: emit capped slices immediately
        if g["chars"] > _MAX_WINDOW_CHARS or len(g["blocks"]) > _MAX_WINDOW_BLOCKS:
            flush_buf()
            for win in _split_parts_by_caps(g["heading"], g["parts"], g["blocks"]):
                windows.append(win)
            continue

        if buf is None:
            buf = {
                "heading": g["heading"],
                "parts": list(g["parts"]),
                "blocks": list(g["blocks"]),
                "chars": g["chars"],
            }
            if buf["chars"] >= _TARGET_MIN:
                flush_buf()
            continue

        merge_ok = buf["chars"] < _MIN_MERGE_CHARS or (
            buf["chars"] + g["chars"] <= _TARGET_MAX
            and buf["chars"] < _TARGET_MIN
            and len(buf["blocks"]) + len(g["blocks"]) <= _MAX_WINDOW_BLOCKS
        )
        if merge_ok:
            if not buf["heading"] and g["heading"]:
                buf["heading"] = g["heading"]
            buf["parts"].extend(g["parts"])
            buf["blocks"].extend(g["blocks"])
            buf["chars"] += g["chars"]
            if buf["chars"] >= _TARGET_MIN or len(buf["blocks"]) >= _MAX_WINDOW_BLOCKS:
                flush_buf()
        else:
            flush_buf()
            buf = {
                "heading": g["heading"],
                "parts": list(g["parts"]),
                "blocks": list(g["blocks"]),
                "chars": g["chars"],
            }
            if buf["chars"] >= _TARGET_MIN:
                flush_buf()
    flush_buf()
    return windows


def summarize_book_sections(
    db: Session,
    *,
    book_id: UUID,
    force: bool = False,
) -> dict[str, Any]:
    """
    Build section_summaries for a book.
    Also fills empty chapters.summary from section summaries.
    Does not commit.
    """
    chapters = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.book_id == book_id)
            .order_by(Chapter.order_index.asc())
        ).all()
    )
    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(DocumentBlock.book_id == book_id)
            .order_by(DocumentBlock.order_index.asc())
        ).all()
    )
    if not blocks:
        return {"sections": 0, "created": 0, "skipped": 0, "fallback": 0}

    def _block_chapter_ids(b: DocumentBlock) -> list[UUID]:
        ids: list[UUID] = []
        raw = getattr(b, "chapter_ids", None)
        if isinstance(raw, list):
            for x in raw:
                try:
                    ids.append(UUID(str(x)))
                except Exception:
                    continue
        if b.chapter_id and b.chapter_id not in ids:
            ids.append(b.chapter_id)
        return ids

    # Membership follows the block (PDF-page hang); boundary pages → multi chapter.
    blocks_by_chapter: dict[UUID | None, list[DocumentBlock]] = {}
    for b in blocks:
        cids = _block_chapter_ids(b)
        if not cids:
            blocks_by_chapter.setdefault(None, []).append(b)
            continue
        for cid in cids:
            blocks_by_chapter.setdefault(cid, []).append(b)

    # Keep chapter block lists in reading order
    for cid, lst in list(blocks_by_chapter.items()):
        lst.sort(key=lambda x: (x.order_index or 0, x.page_number or 0))

    content_chapters = [
        ch
        for ch in chapters
        if (ch.title or "").strip() not in _SKIP_TITLES and blocks_by_chapter.get(ch.id)
    ]

    existing = {
        (row.chapter_id, row.order_index): row
        for row in db.scalars(
            select(SectionSummary).where(SectionSummary.book_id == book_id)
        ).all()
    }

    created = 0
    skipped = 0
    fallback = 0
    model_used: str | None = None

    work_items: list[tuple[Chapter | None, list[DocumentBlock]]] = []
    if content_chapters:
        for ch in content_chapters:
            work_items.append((ch, blocks_by_chapter.get(ch.id, [])))
    else:
        root = next(
            (c for c in chapters if (c.title or "").strip() in _SKIP_TITLES),
            chapters[0] if chapters else None,
        )
        work_items.append((root, blocks))

    planned: list[dict[str, Any]] = []
    for ch, ch_blocks in work_items:
        windows = _build_windows(ch_blocks)
        for idx, win in enumerate(windows):
            planned.append(
                {
                    "chapter": ch,
                    "order_index": idx,
                    "window": win,
                    "hash": _hash_text(win["body"]),
                }
            )

    if not planned:
        return {"sections": 0, "created": 0, "skipped": 0, "fallback": 0}

    payload_rows: list[dict[str, Any] | None] = [None] * len(planned)
    llm_jobs: list[dict[str, Any]] = []
    llm_indices: list[int] = []

    for i, item in enumerate(planned):
        ch = item["chapter"]
        ch_id = ch.id if ch else None
        key = (ch_id, item["order_index"])
        old = existing.get(key)
        win = item["window"]
        title = win["heading"] or (ch.title if ch else "段组")
        blocks_list: list[DocumentBlock] = win["blocks"]
        base = {
            "id": old.id if old else uuid.uuid4(),
            "chapter_id": ch_id,
            "order_index": item["order_index"],
            "page_start": win.get("page_start"),
            "page_end": win.get("page_end"),
            "heading_title": win.get("heading") or None,
            "block_id_start": blocks_list[0].id if blocks_list else None,
            "block_id_end": blocks_list[-1].id if blocks_list else None,
            "source_text_hash": item["hash"],
            "blocks_list": blocks_list,
            "body": win["body"],
            "chars": win["chars"],
            "title": str(title),
        }

        if (
            not force
            and old
            and old.source_text_hash == item["hash"]
            and (old.summary or "").strip()
        ):
            skipped += 1
            payload_rows[i] = {
                **{k: v for k, v in base.items() if k not in {"blocks_list", "body", "chars", "title"}},
                "summary": old.summary,
                "summary_meta": dict(old.summary_meta or {}),
            }
        else:
            llm_jobs.append({"title": base["title"], "body": base["body"]})
            llm_indices.append(i)
            payload_rows[i] = base

    if llm_jobs:
        from backend.services.summary_llm import map_summary_llm

        llm_results = map_summary_llm(llm_jobs, system=_SECTION_SYSTEM)
        for job_i, planned_i in enumerate(llm_indices):
            base = payload_rows[planned_i]
            assert base is not None
            summary, model_name = llm_results[job_i]
            model_used = model_name or model_used
            origin = "llm"
            if not summary:
                summary = extractive_fallback(str(base.pop("body", "")))
                origin = "extractive"
                fallback += 1
            else:
                base.pop("body", None)
            chars = base.pop("chars", 0)
            blocks_list = base.pop("blocks_list", [])
            base.pop("title", None)
            summary = clean_summary_text(summary, 800)
            base["summary"] = summary
            # Track consecutive word-block span + multi-chapter membership
            span_chapter_ids: list[str] = []
            seen_ch: set[str] = set()
            for bl in blocks_list:
                for cid in _block_chapter_ids(bl):
                    s = str(cid)
                    if s not in seen_ch:
                        seen_ch.add(s)
                        span_chapter_ids.append(s)
            base["summary_meta"] = {
                "model": model_name,
                "origin": origin,
                "updated_at": utcnow_iso(),
                "char_count": chars,
                "block_count": len(blocks_list),
                "page_authority": "pdf_display",
                "chapter_ids": span_chapter_ids,
                "consecutive_blocks": True,
            }
            payload_rows[planned_i] = base
            created += 1

    final_rows: list[dict[str, Any]] = []
    for row in payload_rows:
        if not row:
            continue
        row.pop("blocks_list", None)
        row.pop("body", None)
        row.pop("chars", None)
        row.pop("title", None)
        final_rows.append(row)
    payload_rows = final_rows

    db.execute(delete(SectionSummary).where(SectionSummary.book_id == book_id))
    db.flush()
    for row in payload_rows:
        db.add(
            SectionSummary(
                id=row["id"],
                book_id=book_id,
                chapter_id=row["chapter_id"],
                order_index=row["order_index"],
                page_start=row["page_start"],
                page_end=row["page_end"],
                heading_title=row["heading_title"],
                block_id_start=row["block_id_start"],
                block_id_end=row["block_id_end"],
                source_text_hash=row["source_text_hash"],
                summary=row["summary"],
                summary_meta=row["summary_meta"],
            )
        )

    # Chapter-level text is produced by chapter_summarize's hierarchical reduce;
    # section summaries only feed it as reduce input (never concatenated here).
    chapter_filled = 0

    db.flush()
    return {
        "sections": len(payload_rows),
        "created": created,
        "skipped": skipped,
        "fallback": fallback,
        "chapter_filled": chapter_filled,
        "model": model_used,
    }
