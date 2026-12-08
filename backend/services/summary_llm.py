"""Shared LLM helpers for chapter / section / entity text summaries."""

from __future__ import annotations

import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Callable

from backend.core.config import get_settings

logger = logging.getLogger(__name__)

SUMMARY_MIN = 80
SUMMARY_MAX = 280
MAX_INPUT_CHARS = 6000

# Reduce-stage prompt: merge batch summaries into one chapter summary.
_REDUCE_SYSTEM = (
    "你是教材编辑助手。下面是同一章节分批生成的要点摘要，请合并成一段连贯摘要。"
    "只合并给定内容，不补充新信息；去重，保留关键术语；用中文。"
    '输出严格 JSON：{"summary":"..."}，摘要 300-600 字，'
    "覆盖本章学习目标与核心要点。"
)

_sem: threading.Semaphore | None = None
_sem_n = 0
_sem_lock = threading.Lock()
_local_sem: threading.Semaphore | None = None
_local_sem_n = 0

# Artifacts older pipelines leaked into stored summaries.
_IMG_TAG_RE = re.compile(r"\[图\s*id=[^\]]*\]?")
_LANG_TAG_RE = re.compile(r"language\s*[:=]?\s*chinese\b|语言\s*[:：]\s*中文", re.I)
_LEAD_LABEL_RE = re.compile(r"^(?:摘要|内容摘要|本段组摘要|章节摘要|要点)\s*[:：]\s*")
_CODE_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def clean_summary_text(text: str, limit: int | None = None) -> str:
    """Strip leaked figure ids / language tags / label prefixes from a summary."""
    out = _IMG_TAG_RE.sub("", text or "")
    out = _LANG_TAG_RE.sub("", out)
    out = _LEAD_LABEL_RE.sub("", out.strip())
    out = _CODE_FENCE_RE.sub("", out.strip())
    out = re.sub(r"[ \t\u3000]+", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    out = out.strip()
    if limit and len(out) > limit:
        cut = out[:limit]
        for sep in ("。", "！", "？", "\n", "；", ";"):
            idx = cut.rfind(sep)
            if idx >= max(40, limit // 2):
                return cut[: idx + 1].strip()
        return cut.rstrip() + "…"
    return out


def _forced_model() -> str:
    return (get_settings().summary_force_model or "").strip()


def _local_semaphore() -> threading.Semaphore:
    """Small pool for llama.cpp slots (it serves few concurrent requests)."""
    global _local_sem, _local_sem_n
    n = max(1, int(getattr(get_settings(), "summary_local_concurrency", 0) or 2))
    with _sem_lock:
        if _local_sem is None or _local_sem_n != n:
            _local_sem = threading.Semaphore(n)
            _local_sem_n = n
        return _local_sem


def _llm_semaphore() -> threading.Semaphore:
    global _sem, _sem_n
    settings = get_settings()
    n = max(1, int(settings.summary_llm_concurrency or 200))
    with _sem_lock:
        if _sem is None or _sem_n != n:
            _sem = threading.Semaphore(n)
            _sem_n = n
            logger.info("summary LLM concurrency set to %s", n)
        return _sem


def parse_summary_json(content: str, max_chars: int = SUMMARY_MAX) -> str | None:
    limit = max(SUMMARY_MIN, int(max_chars or SUMMARY_MAX))
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    brace = text.find("{")
    if brace >= 0:
        end = text.rfind("}")
        if end > brace:
            try:
                raw = json.loads(text[brace : end + 1])
                summary = str(raw.get("summary") or "").strip()
                if summary:
                    return summary[:limit]
            except json.JSONDecodeError:
                pass
        m = re.search(
            r'"summary"\s*:\s*"(.*?)(?<!\\)"',
            text[brace:],
            flags=re.DOTALL,
        )
        if m:
            try:
                summary = json.loads(f'"{m.group(1)}"')
            except json.JSONDecodeError:
                summary = m.group(1).replace('\\"', '"').replace("\\n", " ")
            summary = re.sub(r"\s+", " ", str(summary)).strip()
            if len(summary) >= SUMMARY_MIN:
                return summary[:limit]
        # Truncated completion: the JSON was cut before its closing quote/brace.
        # Salvage the partial summary instead of throwing the whole answer away.
        tail = re.search(r'"summary"\s*:\s*"(.*)$', text[brace:], flags=re.DOTALL)
        if tail:
            partial = tail.group(1)
            # Drop a dangling escape / quote fragment at the cut point.
            partial = re.sub(r"\\$", "", partial)
            partial = re.sub(r'"[^"]*$', "", partial) if partial.count('"') % 2 else partial
            partial = (
                partial.replace("\\n", " ").replace('\\"', '"').replace("\\\\", "\\")
            )
            partial = re.sub(r"\s+", " ", partial).strip(" ，,;；:：")
            if len(partial) >= SUMMARY_MIN:
                return clean_summary_text(partial, limit)
    cleaned = re.sub(r"\s+", " ", text).strip()
    if cleaned.startswith("{") and '"summary"' in cleaned:
        return None
    if len(cleaned) >= SUMMARY_MIN:
        return cleaned[:SUMMARY_MAX]
    return None


def extractive_fallback(body: str, max_len: int = SUMMARY_MAX) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", body or "")
    cleaned = _IMG_TAG_RE.sub(" ", cleaned)
    cleaned = _LANG_TAG_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[:max_len]
    for sep in ("。", "！", "？", ".", "!", "?"):
        idx = cut.rfind(sep)
        if idx >= SUMMARY_MIN:
            return cut[: idx + 1]
    return cut + "…"


def _summary_limits() -> tuple[int, int]:
    """(max_input_chars, max_tokens) from settings, with safe fallbacks."""
    settings = get_settings()
    max_input = int(getattr(settings, "summary_max_input_chars", 0) or MAX_INPUT_CHARS)
    max_tokens = int(getattr(settings, "summary_max_tokens", 0) or 1200)
    return max(500, max_input), max(200, max_tokens)


def call_summary_llm(
    *,
    title: str,
    body: str,
    system: str,
    max_chars: int | None = None,
) -> tuple[str | None, str | None]:
    """Returns (summary, model_name). Concurrency-limited across threads.

    ``max_chars`` caps the returned summary (default section-length SUMMARY_MAX);
    chapter-level reduce passes a larger cap so chapters can stay richer.
    """
    from backend.services.model_router import (
        ModelRouteExhausted,
        chat_one_model,
        chat_with_failover,
        ensure_llm_ready_for_slot,
    )

    forced = _forced_model()
    if not forced and not ensure_llm_ready_for_slot("summary"):
        return None, None

    max_input, max_tokens = _summary_limits()
    # A chapter/overview-length answer needs a bigger budget than a section: a
    # truncated completion produces invalid JSON and used to be dropped silently.
    wanted = max_chars or SUMMARY_MAX
    if wanted > SUMMARY_MAX:
        max_tokens = max(max_tokens, int(wanted * 3))
    payload_body = body or ""
    if len(payload_body) > max_input:
        # Loud, not silent: callers that pass oversized bodies must batch instead
        # (chapter hierarchical summarize), otherwise this is content loss.
        logger.warning(
            "summary input truncated title=%s %s>%s chars",
            title[:60],
            len(payload_body),
            max_input,
        )
        payload_body = payload_body[:max_input]
    user = (
        f"标题：{title}\n\n"
        f"正文：\n{payload_body}\n\n"
        "请输出 JSON：{\"summary\":\"...\"}"
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    try:
        if forced:
            with _local_semaphore():
                content = chat_one_model(
                    forced,
                    messages,
                    temperature=0.2,
                    max_tokens=max_tokens,
                )
            model_name = forced
        else:
            with _llm_semaphore():
                content, model_name = chat_with_failover(
                    "summary",
                    messages,
                    temperature=0.2,
                    max_tokens=max_tokens,
                )
        parsed = parse_summary_json(content, max_chars or SUMMARY_MAX)
        if parsed:
            parsed = clean_summary_text(parsed, max_chars or SUMMARY_MAX)
        return parsed, model_name
    except ModelRouteExhausted as exc:
        logger.warning("summary LLM exhausted title=%s: %s", title[:80], exc)
        return None, None
    except Exception as exc:  # noqa: BLE001
        logger.warning("summary LLM failed title=%s: %s", title[:80], exc)
        return None, None


def map_summary_llm(
    jobs: list[dict[str, Any]],
    *,
    system: str,
    title_key: str = "title",
    body_key: str = "body",
    max_chars: int | None = None,
) -> list[tuple[str | None, str | None]]:
    """
    Run many summary LLM calls in parallel (capped by summary_llm_concurrency).
    Each job dict must include title/body keys. Returns results in the same order.
    """
    if not jobs:
        return []
    workers = max(1, int(get_settings().summary_llm_concurrency or 200))
    if _forced_model():
        # llama.cpp serves few slots; don't park hundreds of threads on it.
        workers = max(1, min(workers, 16))
    workers = min(len(jobs), workers)
    results: list[tuple[str | None, str | None] | None] = [None] * len(jobs)

    def _one(idx: int, job: dict[str, Any]) -> tuple[int, tuple[str | None, str | None]]:
        return idx, call_summary_llm(
            title=str(job.get(title_key) or "未命名"),
            body=str(job.get(body_key) or ""),
            system=system,
            max_chars=max_chars,
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_one, i, job) for i, job in enumerate(jobs)]
        for fut in as_completed(futs):
            idx, pair = fut.result()
            results[idx] = pair
    return [r or (None, None) for r in results]


def _split_batches(parts: list[str], batch_chars: int) -> list[str]:
    """Greedy group parts into batches of at most ``batch_chars`` characters."""
    batches: list[str] = []
    cur: list[str] = []
    cur_chars = 0
    for part in parts:
        text = (part or "").strip()
        if not text:
            continue
        add = len(text) + 1
        if cur and cur_chars + add > batch_chars:
            batches.append("\n".join(cur))
            cur = []
            cur_chars = 0
        cur.append(text)
        cur_chars += add
    if cur:
        batches.append("\n".join(cur))
    return batches


def summarize_hierarchical(
    title: str,
    parts: list[str],
    *,
    system: str,
    batch_chars: int | None = None,
    reduce_system: str | None = None,
    max_chars: int | None = None,
    batch_max_chars: int | None = None,
) -> tuple[str | None, str | None, dict[str, Any]]:
    """Map-reduce summarization so no input is dropped by the prompt cap.

    ``parts`` are ordered text fragments (section summaries or window bodies).
    When they fit in one batch this is a plain single call; otherwise batches are
    summarized in parallel and the batch summaries are reduced, repeating the
    reduce level until the merged text fits.

    ``batch_max_chars`` caps each map-stage summary (keep it small so batches stay
    cheap); ``max_chars`` caps the final reduce output (chapter-level, richer).

    Returns ``(summary, model_name, meta)`` where meta records input size,
    batch count and reduce depth — callers store it in summary_meta for audits.
    """
    settings = get_settings()
    batch = int(batch_chars or getattr(settings, "chapter_summary_batch_chars", 0) or 4500)
    batch = max(1000, batch)
    used_reduce_prompt = reduce_system or _REDUCE_SYSTEM
    out_cap = max(SUMMARY_MIN, int(max_chars or SUMMARY_MAX))
    map_cap = max(SUMMARY_MIN, int(batch_max_chars or out_cap))

    cleaned = [str(p).strip() for p in (parts or []) if str(p or "").strip()]
    total_chars = sum(len(p) + 1 for p in cleaned)
    meta: dict[str, Any] = {"input_chars": total_chars, "batches": 0, "levels": 0}

    if not cleaned:
        return None, None, meta

    if total_chars <= batch:
        summary, model = call_summary_llm(
            title=title, body="\n".join(cleaned), system=system, max_chars=out_cap
        )
        meta["batches"] = 1
        meta["levels"] = 1
        return summary, model, meta

    batches = _split_batches(cleaned, batch)
    meta["batches"] = len(batches)
    jobs = [{"title": f"{title}（第{i}部分）", "body": b} for i, b in enumerate(batches, 1)]
    results = map_summary_llm(jobs, system=system, max_chars=map_cap)

    model: str | None = None
    level_summaries: list[str] = []
    fallback_batches = 0
    for (summary, used), batch_body in zip(results, batches):
        model = used or model
        if summary:
            level_summaries.append(summary)
            continue
        # Never drop a batch: extractive text keeps reduce coverage at 100%.
        fallback_batches += 1
        level_summaries.append(extractive_fallback(batch_body, max_len=map_cap))
    if fallback_batches:
        meta["fallback_batches"] = fallback_batches

    if not level_summaries:
        return None, model, meta
    if len(level_summaries) == 1:
        meta["levels"] = 1
        return level_summaries[0][:out_cap], model, meta

    levels = 0
    while True:
        levels += 1
        joined = "\n".join(f"- {s}" for s in level_summaries)
        if len(joined) <= batch:
            summary, used = call_summary_llm(
                title=title,
                body=joined,
                system=used_reduce_prompt,
                max_chars=out_cap,
            )
            model = used or model
            meta["levels"] = levels
            meta["reduce_chars"] = len(joined)
            return summary, model, meta

        # Merged text still too long: compress each group again before reducing.
        sub_batches = _split_batches(level_summaries, batch)
        sub_jobs = [
            {"title": f"{title}（合并{levels}.{i}）", "body": b}
            for i, b in enumerate(sub_batches, 1)
        ]
        sub_results = map_summary_llm(
            sub_jobs, system=used_reduce_prompt, max_chars=map_cap
        )
        level_summaries = [s for s, _ in sub_results if s]
        model = next((m for _, m in sub_results if m), model)
        if not level_summaries:
            return None, model, meta


def map_bounded(
    items: list[Any],
    fn: Callable[[Any], Any],
    *,
    max_workers: int | None = None,
) -> list[Any]:
    """Generic parallel map with the same concurrency budget."""
    if not items:
        return []
    workers = max_workers or max(1, int(get_settings().summary_llm_concurrency or 200))
    workers = min(len(items), workers)
    out: list[Any | None] = [None] * len(items)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(fn, item): i for i, item in enumerate(items)}
        for fut in as_completed(futs):
            out[futs[fut]] = fut.result()
    return out
