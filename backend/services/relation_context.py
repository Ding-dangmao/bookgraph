"""Build compact relation context: entity catalog + only the text blocks where entities occur.

Relation extraction must NOT be fed the whole book. Instead, for every fixed
entity we locate the document blocks that mention it, keep short snippets, and
group them so several entities co-occur in one block become strong edge hints.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any, Iterable
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Text-bearing block types only (skip figures/formulas/noise).
_CONTEXT_BLOCK_TYPES = ("paragraph", "heading", "list", "table", "code", "footnote")

# Exercise/index blocks co-mention many entities but carry no real edges.
_EXAM_MARKERS = (
    "名词解释",
    "问答题",
    "思考题",
    "选择题",
    "填空题",
    "简答题",
    "病例讨论",
    "习题",
)


def _norm(text: str) -> str:
    """NFKC (OCR uses ⼆/⾁ compatibility chars) + drop whitespace + lowercase."""
    t = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", "", t).lower()


def _snippet(content: str, display: str, width: int) -> str:
    """Take a ``width``-char window around the first occurrence of ``display``."""
    idx = content.find(display)
    if idx < 0:
        # OCR variants: fall back to a short prefix of the entity name.
        for n in (6, 4, 3):
            if len(display) < n:
                continue
            idx = content.find(display[:n])
            if idx >= 0:
                break
    if idx < 0:
        idx = 0
    start = max(0, idx - width // 3)
    end = min(len(content), start + width)
    out = content[start:end].strip()
    if start > 0:
        out = "…" + out
    if end < len(content):
        out = out + "…"
    return out


def build_relation_context(
    db: Session,
    book_id: UUID,
    entities: Iterable[dict[str, Any]],
    *,
    max_blocks: int = 400,
    max_chars: int = 120_000,
    snippet_chars: int = 600,
    per_entity_blocks: int = 4,
) -> dict[str, Any]:
    """Return ``{"text": ..., "stats": ...}`` for the relation prompt.

    ``text`` only contains entity-occurrence blocks, never the whole book.
    Blocks mentioning several entities are prioritised because they are the
    best evidence for edges.
    """
    ent_rows: list[tuple[str, list[str]]] = []
    seen_names: set[str] = set()
    for e in entities:
        name = str(e.get("name") or "").strip()
        if not name or _norm(name) in seen_names:
            continue
        seen_names.add(_norm(name))
        aliases = [str(a).strip() for a in (e.get("aliases") or []) if str(a).strip()]
        ent_rows.append((name, aliases))
    if not ent_rows:
        return {"text": "", "stats": {"entities": 0, "blocks": 0, "chars": 0}}

    needles: list[tuple[str, str]] = []  # (needle_lower, display_name)
    for name, aliases in ent_rows:
        for cand in [name, *aliases]:
            n = _norm(cand)
            if len(n) >= 2:
                needles.append((n, name))
    # Longest needles first so "卷积神经网络" wins over "神经网络".
    needles.sort(key=lambda x: len(x[0]), reverse=True)

    rows = db.execute(
        text(
            """
            select b.id::text as id, b.page_number, b.block_type, b.content,
                   c.title as chapter_title
            from document_blocks b
            left join chapters c on c.id = b.chapter_id
            where b.book_id = :b
              and b.block_type = any(:types)
              and length(coalesce(b.content,'')) >= 20
            order by b.order_index
            """
        ),
        {"b": str(book_id), "types": list(_CONTEXT_BLOCK_TYPES)},
    ).mappings().all()

    candidates: list[dict[str, Any]] = []
    per_entity_hits: dict[str, int] = {}
    skipped_exam = 0
    for row in rows:
        content = str(row["content"] or "")
        head = content[:200]
        if any(m in head for m in _EXAM_MARKERS):
            skipped_exam += 1
            continue
        low = _norm(content)
        matched: list[str] = []
        for needle, display in needles:
            if needle in low and display not in matched:
                matched.append(display)
        if not matched or len(matched) > 6:
            continue
        candidates.append(
            {
                "id": row["id"],
                "page": row["page_number"],
                "chapter": (row["chapter_title"] or "").strip(),
                "content": content,
                "entities": matched,
                "score": len(matched),
            }
        )

    # Keep every entity represented: best (highest co-occurrence) blocks first.
    candidates.sort(key=lambda c: (-c["score"], c["page"] or 0))
    selected: list[dict[str, Any]] = []
    used_chars = 0
    for cand in candidates:
        if len(selected) >= max_blocks or used_chars >= max_chars:
            break
        fresh = [n for n in cand["entities"] if per_entity_hits.get(n, 0) < per_entity_blocks]
        if not fresh and cand["score"] < 2:
            continue
        snippet = _snippet(cand["content"], fresh[0] if fresh else cand["entities"][0], snippet_chars)
        cost = len(snippet) + 120
        if used_chars + cost > max_chars:
            continue
        for n in cand["entities"]:
            per_entity_hits[n] = per_entity_hits.get(n, 0) + 1
        selected.append({**cand, "snippet": snippet})
        used_chars += cost

    lines: list[str] = []
    for cand in selected:
        loc = f"p.{cand['page']}" if cand["page"] is not None else "p.?"
        chapter = f" | {cand['chapter']}" if cand["chapter"] else ""
        lines.append(
            f"[block {cand['id'][:8]} {loc}{chapter}] 实体: {'、'.join(cand['entities'])}\n"
            f"原文: \"{cand['snippet']}\""
        )
    body = "\n\n".join(lines)
    missing = [n for n, _ in ent_rows if per_entity_hits.get(n, 0) == 0]
    stats = {
        "entities": len(ent_rows),
        "entities_with_blocks": len(ent_rows) - len(missing),
        "entities_without_blocks": len(missing),
        "missing_sample": missing[:10],
        "candidate_blocks": len(candidates),
        "skipped_exam_blocks": skipped_exam,
        "blocks": len(selected),
        "chars": len(body),
        "source_chars": sum(len(str(r["content"] or "")) for r in rows),
    }
    logger.info("relation context book=%s %s", book_id, stats)
    return {"text": body, "stats": stats}


def render_entity_catalog(entities: Iterable[dict[str, Any]], *, desc_chars: int = 160) -> list[dict[str, Any]]:
    catalog: list[dict[str, Any]] = []
    for e in entities:
        name = str(e.get("name") or "").strip()
        if not name:
            continue
        catalog.append(
            {
                "name": name,
                "entity_type": e.get("entity_type") or "Concept",
                "description": (str(e.get("description") or ""))[:desc_chars],
            }
        )
    return catalog
