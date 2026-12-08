"""LLM compose explore answers grounded on knowledge + retrieved figures."""

from __future__ import annotations

import logging
import re
from typing import Any

from backend.schemas.explore import ExploreAnswerOut, ExploreImageOut

logger = logging.getLogger(__name__)


def _figure_brief(images: list[ExploreImageOut], limit: int = 6) -> list[dict[str, Any]]:
    briefs: list[dict[str, Any]] = []
    for i, img in enumerate(images[:limit], 1):
        briefs.append(
            {
                "ref": f"图{i}",
                "block_id": img.block_id or img.id,
                "title": img.figure_title or img.caption or img.vision_object_identity or f"插图{i}",
                "book": img.book_title or "",
                "page": img.page_number,
                "summary": (img.vision_summary or img.vision_teaching_point or img.caption or "")[
                    :280
                ],
                "object": img.vision_object_identity or "",
            }
        )
    return briefs


def compose_answer_with_figures(
    *,
    query: str,
    focus: str,
    seed_names: list[str],
    bullets: list[str],
    images: list[ExploreImageOut],
    base_status: str = "ok",
) -> ExploreAnswerOut | None:
    """Ask LLM to write a short grounded answer that cites [图N] figures.

    Returns None on failure so caller can fall back to template answer.
    """
    if not seed_names and not bullets and not images:
        return None

    from backend.services.model_router import (
        ModelRouteExhausted,
        chat_with_failover,
        ensure_llm_ready_for_slot,
    )

    if not ensure_llm_ready_for_slot("explore_compose"):
        logger.info("explore compose skip (llm not ready)")
        return None

    briefs = _figure_brief(images, limit=6)
    fig_lines = []
    for b in briefs:
        fig_lines.append(
            f"- [{b['ref']}] {b['title']} "
            f"(书={b['book'] or '—'} p={b['page'] or '—'}; 对象={b['object'] or '—'}): "
            f"{b['summary'] or '（无摘要）'}"
        )
    knowledge_lines = [f"- {x}" for x in bullets[:10]]
    prompt = (
        f"用户问题：{query}\n"
        f"意图焦点：{focus}\n"
        f"核心实体：{'、'.join(seed_names[:8]) or '（无）'}\n\n"
        f"知识库要点（必须遵守，不可编造教材外事实）：\n"
        + ("\n".join(knowledge_lines) if knowledge_lines else "- （无单元/摘录）")
        + "\n\n教材插图（回答时用 [图N] 引用，没有把握不要硬套）：\n"
        + ("\n".join(fig_lines) if fig_lines else "- （无相关插图）")
        + "\n\n请输出：\n"
        "1) 第一段：2～4 句直接回答\n"
        "2) 随后 3～6 条要点，每条一行，以「- 」开头；仅当插图真正适用当前问题时写 [图N]\n"
        "3) 不确定适用性就不要引用任何图——宁缺毋滥\n"
        "不要输出 Markdown 标题，不要编造未给出的页码/图号。"
    )

    try:
        text, _model = chat_with_failover(
            "explore_compose",
            [
                {
                    "role": "system",
                    "content": (
                        "你是教材知识助教。只根据给定知识要点与插图说明作答，"
                        "保持简洁、可教学；引用插图格式必须是 [图1] [图2] 这种。"
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
            max_tokens=900,
        )
        text = (text or "").strip()
    except ModelRouteExhausted as exc:
        logger.warning("explore compose llm exhausted: %s", exc)
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("explore compose llm failed: %s", exc)
        return None

    if not text:
        return None

    lines = [ln.rstrip() for ln in text.splitlines()]
    summary_parts: list[str] = []
    out_bullets: list[str] = []
    for ln in lines:
        s = ln.strip()
        if not s:
            if summary_parts and not out_bullets:
                continue
            continue
        if s.startswith(("- ", "* ", "• ")):
            out_bullets.append(s[2:].strip())
        elif re.match(r"^\d+[.)、]\s*", s):
            out_bullets.append(re.sub(r"^\d+[.)、]\s*", "", s).strip())
        elif not out_bullets:
            summary_parts.append(s)
        else:
            out_bullets.append(s)

    summary = " ".join(summary_parts).strip() or text.split("\n", 1)[0].strip()
    if not out_bullets:
        # fallback: keep template bullets if LLM returned only a paragraph
        out_bullets = bullets[:8]

    cited = sorted(
        {
            m.group(1)
            for m in re.finditer(r"\[图\s*(\d+)\]", summary + "\n" + "\n".join(out_bullets))
        },
        key=int,
    )
    figure_refs = []
    for num in cited:
        idx = int(num) - 1
        if 0 <= idx < len(briefs):
            figure_refs.append(briefs[idx])
    # Never soft-attach uncited figures — avoids 乱用插图.
    status = base_status if base_status in {"ok", "partial", "insufficient", "empty"} else "ok"
    return ExploreAnswerOut(
        summary=summary[:1200],
        bullets=[b[:400] for b in out_bullets[:10]],
        grounded=True,
        status=status,  # type: ignore[arg-type]
        composed_by="llm",
        figure_refs=figure_refs,
    )


__all__ = ["compose_answer_with_figures"]
