"""Generate paragraph-grounded chapter/section summaries for TOPC prompt fallback."""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.enums import BlockType
from backend.models.chapter import Chapter, DocumentBlock
from backend.models.summary import SectionSummary
from backend.services.section_summarize import _build_windows

logger = logging.getLogger(__name__)

_WINDOW_CHARS = 3500
_SUMMARY_MIN = 80
_SUMMARY_MAX = 280
# Chapter summaries are the reduce of many batches, so they get more room than a
# single section summary; batch summaries stay tight to keep map calls cheap.
_CHAPTER_SUMMARY_MAX = 600
_BATCH_SUMMARY_MAX = 240
_SKIP_TITLES = {"根目录", "全文", "目录"}

_CHAPTER_SYSTEM = (
    "你是教材编辑助手。根据章节正文写忠实摘要，不发明未出现内容；用中文。"
    "输出严格 JSON：{\"summary\":\"...\"}，摘要 300-600 字，"
    "涵盖本章学习目标与核心要点。"
)


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _block_text(block: DocumentBlock) -> str:
    if (block.block_type or "").lower() == BlockType.IMAGE.value:
        from backend.services.book_images import caption_for_image_block

        caption = caption_for_image_block(block)
        page = f" p.{block.page_number}" if block.page_number else ""
        if caption:
            return f"[图 id={block.id}{page} caption={caption}]"
        return f"[图 id={block.id}{page}]"
    text = (block.content or "").strip()
    if not text:
        return ""
    if text.startswith("[图片]"):
        from backend.services.book_images import caption_for_image_block

        caption = caption_for_image_block(block)
        page = f" p.{block.page_number}" if block.page_number else ""
        return (
            f"[图 id={block.id}{page} caption={caption}]"
            if caption
            else f"[图 id={block.id}{page}]"
        )
    # Strip markdown TOC links noise lightly
    if re.match(r"^\[.+\]\(#[^)]+\)$", text):
        return ""
    return text


def _window_bodies(all_blocks: list[DocumentBlock]) -> list[tuple[str, str, int]]:
    """Split flat block stream into windows. Returns (title_hint, body, block_count)."""
    windows: list[tuple[str, str, int]] = []
    buf: list[str] = []
    buf_count = 0
    buf_chars = 0
    window_idx = 0

    def flush() -> None:
        nonlocal buf, buf_count, buf_chars, window_idx
        if not buf:
            return
        window_idx += 1
        title = f"段落段组 {window_idx}"
        windows.append((title, "\n".join(buf), buf_count))
        buf = []
        buf_count = 0
        buf_chars = 0

    for block in all_blocks:
        text = _block_text(block)
        if not text:
            continue
        if buf_chars + len(text) > _WINDOW_CHARS and buf:
            flush()
        buf.append(text)
        buf_count += 1
        buf_chars += len(text) + 1
    flush()
    return windows


def _extractive_fallback(body: str, max_len: int = _SUMMARY_MAX) -> str:
    """No-LLM fallback: first substantial sentences."""
    cleaned = re.sub(r"\s+", " ", body).strip()
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[:max_len]
    for sep in ("。", "！", "？", ".", "!", "?"):
        idx = cut.rfind(sep)
        if idx >= _SUMMARY_MIN:
            return cut[: idx + 1]
    return cut + "…"


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:32]


def _chapter_block_map(
    blocks: list[DocumentBlock],
) -> dict[UUID | None, list[DocumentBlock]]:
    """Group blocks by every chapter they hang on (PDF-page membership)."""
    out: dict[UUID | None, list[DocumentBlock]] = {}
    for b in blocks:
        ids: list[UUID] = []
        raw = getattr(b, "chapter_ids", None)
        if isinstance(raw, list):
            for x in raw:
                try:
                    ids.append(UUID(str(x)))
                except (TypeError, ValueError):
                    continue
        if b.chapter_id and b.chapter_id not in ids:
            ids.append(b.chapter_id)
        if not ids:
            out.setdefault(None, []).append(b)
            continue
        for cid in ids:
            out.setdefault(cid, []).append(b)
    for lst in out.values():
        lst.sort(key=lambda x: (x.order_index or 0, x.page_number or 0))
    return out


def _sections_by_chapter(db: Session, book_id: UUID) -> dict[UUID, list[str]]:
    """Ordered section summaries per chapter (reduce input for chapter summaries)."""
    out: dict[UUID, list[str]] = {}
    for sec in db.scalars(
        select(SectionSummary)
        .where(SectionSummary.book_id == book_id)
        .order_by(SectionSummary.order_index.asc())
    ).all():
        text = (sec.summary or "").strip()
        if text and sec.chapter_id:
            out.setdefault(sec.chapter_id, []).append(text)
    return out


def summarize_book_chapters(
    db: Session,
    *,
    book_id: UUID,
    only_empty: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """
    Fill chapters.summary with a hierarchical (map-reduce) summary.

    Input source per chapter: its section summaries when available, otherwise
    window bodies. Batches are summarized in parallel and reduced, so a long
    chapter no longer loses everything past a single prompt cap.
    When only_empty=True, skip chapters that already have summary.
    Returns stats; does not commit (caller commits).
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
    if not chapters or not blocks:
        return {
            "chapters": len(chapters),
            "summarized": 0,
            "skipped": 0,
            "fallback": 0,
            "error": "no chapters or blocks",
        }

    blocks_by_chapter = _chapter_block_map(blocks)
    sections = _sections_by_chapter(db, book_id)

    # Prefer real content chapters (non-junk titles with blocks).
    content_chapters = [
        ch
        for ch in chapters
        if (ch.title or "").strip() not in _SKIP_TITLES and blocks_by_chapter.get(ch.id)
    ]

    summarized = 0
    skipped = 0
    fallback = 0
    model_used: str | None = None

    if content_chapters:
        jobs: list[dict[str, Any]] = []
        for ch in content_chapters:
            if only_empty and not force and (ch.summary or "").strip():
                skipped += 1
                continue
            exact = sections.get(ch.id) or []
            if exact:
                parts, origin = exact, "llm_sections"
            else:
                windows = _build_windows(blocks_by_chapter.get(ch.id, []))
                parts = [
                    w["body"] for w in windows if (w.get("body") or "").strip()
                ]
                origin = "llm_blocks"
            if not parts or sum(len(p) for p in parts) < 40:
                skipped += 1
                continue
            jobs.append(
                {
                    "ch": ch,
                    "title": str(ch.title or "章节"),
                    "parts": parts,
                    "origin": origin,
                    "source_hash": _sha("\n".join(parts)),
                }
            )

        if jobs:
            from backend.services.summary_llm import (
                clean_summary_text,
                map_bounded,
                summarize_hierarchical,
            )

            def _run(
                job: dict[str, Any],
            ) -> tuple[str | None, str | None, dict[str, Any]]:
                return summarize_hierarchical(
                    job["title"],
                    job["parts"],
                    system=_CHAPTER_SYSTEM,
                    max_chars=_CHAPTER_SUMMARY_MAX,
                    batch_max_chars=_BATCH_SUMMARY_MAX,
                )

            # Modest outer pool: each job may spawn its own batch pool internally.
            results = map_bounded(jobs, _run, max_workers=min(6, len(jobs)))
            for job, (summary, model_name, meta) in zip(jobs, results):
                model_used = model_name or model_used
                origin = job["origin"]
                if not summary:
                    summary = _extractive_fallback(
                        "\n".join(job["parts"]), max_len=_CHAPTER_SUMMARY_MAX
                    )
                    origin = "extractive"
                    fallback += 1
                ch = job["ch"]
                ch.summary = clean_summary_text(summary, 2000)
                ch.summary_meta = {
                    "model": model_name,
                    "origin": origin,
                    "updated_at": _utcnow_iso(),
                    "char_count": int(meta.get("input_chars") or 0),
                    "batches": int(meta.get("batches") or 0),
                    "levels": int(meta.get("levels") or 0),
                    "source_hash": job["source_hash"],
                }
                summarized += 1
    else:
        # Flat EPUB-style: only root / 全文 — reduce the whole window stream.
        root = next(
            (c for c in chapters if (c.title or "").strip() in _SKIP_TITLES),
            chapters[0],
        )
        if only_empty and not force and (root.summary or "").strip():
            return {
                "chapters": len(chapters),
                "summarized": 0,
                "skipped": len(chapters),
                "fallback": 0,
            }
        windows = _window_bodies(blocks)
        bodies = [body for _, body, _ in windows if (body or "").strip()]
        if not bodies:
            return {
                "chapters": len(chapters),
                "summarized": 0,
                "skipped": len(chapters),
                "fallback": 0,
            }

        from backend.services.summary_llm import (
            clean_summary_text,
            summarize_hierarchical,
        )

        summary, model_name, meta = summarize_hierarchical(
            str(root.title or "全文"),
            bodies,
            system=_CHAPTER_SYSTEM,
            max_chars=_CHAPTER_SUMMARY_MAX,
            batch_max_chars=_BATCH_SUMMARY_MAX,
        )
        model_used = model_name or model_used
        origin = "windowed"
        if not summary:
            summary = _extractive_fallback(
                "\n".join(bodies), max_len=_CHAPTER_SUMMARY_MAX
            )
            origin = "extractive"
            fallback += 1
        root.summary = clean_summary_text(summary, 2000)
        root.summary_meta = {
            "model": model_used,
            "origin": origin,
            "updated_at": _utcnow_iso(),
            "char_count": int(meta.get("input_chars") or 0),
            "batches": int(meta.get("batches") or 0),
            "levels": int(meta.get("levels") or 0),
            "windows": len(bodies),
        }
        summarized = 1

    db.flush()
    return {
        "chapters": len(chapters),
        "summarized": summarized,
        "skipped": skipped,
        "fallback": fallback,
        "model": model_used,
    }
