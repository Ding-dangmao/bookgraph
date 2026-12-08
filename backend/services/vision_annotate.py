"""Annotate book figures with a local OpenAI-compatible VLM (Ollama Qwen3.5)."""

from __future__ import annotations

import io
import json
import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.adapters.vlm import VlmClient, VlmError, get_vlm_client
from backend.core.config import get_settings
from backend.core.enums import BlockType
from backend.models.chapter import DocumentBlock
from backend.services.book_images import (
    caption_for_image_block,
    open_book_image,
    serialize_image_block,
)
from backend.services.document import DocumentNotFoundError
from backend.services.parse import get_active_book

logger = logging.getLogger(__name__)

VisionTier = Literal["batch", "complex"]

VISION_META_KEY = "vision"
VISION_FAIL_KEY = "vision_fail"


def assert_gpu_safe_for_vision() -> None:
    """Block VLM calls when host gpu_insurance marked NEED_REBOOT / BLOCK_VISION."""
    settings = get_settings()
    gate = (settings.vision_gpu_gate_dir or "").strip()
    if not gate:
        return
    root = Path(gate)
    reboot = root / "NEED_REBOOT"
    block = root / "BLOCK_VISION"
    if reboot.is_file():
        detail = reboot.read_text(encoding="utf-8", errors="replace").strip()
        raise VlmError(
            f"GPU NEED_REBOOT (vision blocked): {detail or reboot}. "
            "Reboot the host, then: scripts/gpu_insurance.sh preflight"
        )
    if block.is_file():
        detail = block.read_text(encoding="utf-8", errors="replace").strip()
        raise VlmError(
            f"GPU BLOCK_VISION: {detail or block}. "
            "Try: scripts/gpu_insurance.sh soft-recover"
        )

ANNOTATE_SYSTEM = """你是教材插图理解助手。根据图片、图名与给定的前后文，输出严格 JSON，不要 Markdown 围栏，不要解释。
目标：结合上下文说清「这是什么图、画面里具体是什么对象、用来教什么」，供知识图谱、教程生成与词语→插图混合检索使用。
JSON schema:
{
  "fig_type": "candlestick_chart|line_chart|bar_chart|ui_dialog|ui_screenshot|diagram|table_image|photo|schematic|other",
  "object_identity": "若图指向特定对象，必须写清是什么：如股票简称/代码、软件界面(同花顺/通达信等)、具体指标形态(金叉/死叉/突破)、对话框名称、设备/组件名；泛化示意图则写类别，如「135均线系统示意K线」；无法识别则空字符串",
  "summary": "一句话：对象是什么 + 图在表达什么（须呼应上下文角色）",
  "entities": [{"name": "实体名", "type": "stock|indicator|pattern|ui|software|device|concept|other"}],
  "attributes": {"period": "日线|周线|分钟|分时|未知", "indicators": ["MA13","MA5"], "notes": "形态/区间/关键读数等"},
  "relations": [{"from": "A", "to": "B", "type": "connects|contains|follows|compares|annotates|crosses"}],
  "teaching_point": "结合前后文：这张图想教什么（1-2句）",
  "suitable_contexts": ["适合出现的教学情境/章节主题"],
  "prerequisite_concepts": ["读懂此图最好先了解的概念"],
  "placement_hint": "lead_in|after_definition|worked_example|summary|quiz",
  "keywords": ["检索词1", "检索词2"],
  "ocr_text": "图中可读的关键文字（股票名、指标、按钮、坐标刻度等；没有则空字符串）",
  "confidence": 0.0
}
规则：
- 必须利用给定的章节/图名/前后文；summary 与 teaching_point 要体现图在论证中的角色，但不要复述大段正文。
- 特定对象优先写进 object_identity 与 entities（股票、软件、指标、形态、UI 控件名）；不确定就降低 confidence，不要编造代码/名称。
- suitable_contexts / prerequisite_concepts 写短短语，便于检索与教学生成。
- relations 只写画面里有依据的结构/流程/交叉关系。
"""

_sem: threading.Semaphore | None = None
_sem_n = 0
_sem_lock = threading.Lock()

_FIG_NAME_PAT = re.compile(r"(图\s*\d+\s*[-–—]\s*\d+)\s*([^\n]{0,80})")


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _has_useful_caption(caption: str | None) -> bool:
    c = (caption or "").strip()
    if not c:
        return False
    low = c.lower()
    if low.startswith("[图片]") or low.startswith("images/") or "page_" in low and low.endswith(".jpg"):
        return False
    # Path-only placeholders from MinerU
    if re.fullmatch(r"[\w./\\-]+\.(png|jpe?g|webp|gif)", low):
        return False
    return len(c) >= 2


def assess_trivial_figure(
    image_bytes: bytes,
    caption: str | None = "",
) -> tuple[bool, str, dict[str, Any]]:
    """Detect low-value MinerU scraps (arrow stubs, thin strokes, tiny crops).

    Returns (is_trivial, reason, metrics). Useful captions protect all but empty scraps.
    """
    metrics: dict[str, Any] = {"bytes": len(image_bytes or b"")}
    if not image_bytes:
        return True, "empty_bytes", metrics
    try:
        from PIL import Image  # type: ignore
    except Exception:
        return False, "", metrics
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("L")
        img.load()
    except Exception as exc:  # noqa: BLE001
        metrics["error"] = str(exc)[:120]
        return False, "", metrics

    w, h = img.size
    area = w * h
    min_edge = min(w, h)
    aspect = max(w, h) / float(max(1, min_edge))
    metrics.update({"w": w, "h": h, "area": area, "min_edge": min_edge, "aspect": round(aspect, 2)})

    # Downsample for ink stats
    scale = max(1, max(w, h) // 400)
    small = img.resize((max(1, w // scale), max(1, h // scale)))
    sw, sh = small.size
    pix = list(small.getdata())
    n = max(1, len(pix))
    ink_idx = [i for i, p in enumerate(pix) if p < 230]
    ink_ratio = len(ink_idx) / n
    if ink_idx:
        xs = [i % sw for i in ink_idx]
        ys = [i // sw for i in ink_idx]
        bw = max(xs) - min(xs) + 1
        bh = max(ys) - min(ys) + 1
        fill = len(ink_idx) / float(max(1, bw * bh))
    else:
        fill = 0.0
    metrics.update({"ink_ratio": round(ink_ratio, 4), "ink_fill": round(fill, 4)})

    useful_cap = _has_useful_caption(caption)
    metrics["useful_caption"] = useful_cap

    if useful_cap:
        # Caption present: only drop nearly-blank scraps.
        if area < 8_000 or ink_ratio < 0.03:
            return True, "empty", metrics
        return False, "", metrics

    if area < 25_000:
        return True, "tiny", metrics
    if min_edge < 110:
        return True, "thin", metrics
    if aspect >= 5.5 and min_edge < 170:
        return True, "strip", metrics
    if ink_ratio < 0.06:
        return True, "sparse", metrics
    if metrics["bytes"] < 4_500:
        return True, "tiny_bytes", metrics
    # Thin stroke on a medium white canvas (typical cut arrow fragments).
    if (
        fill < 0.145
        and ink_ratio < 0.145
        and min_edge <= 170
        and area < 110_000
        and aspect >= 3.0
    ):
        return True, "stroke", metrics
    return False, "", metrics


def _semaphore() -> threading.Semaphore:
    global _sem, _sem_n
    n = max(1, int(get_settings().vision_concurrency or 1))
    with _sem_lock:
        if _sem is None or _sem_n != n:
            _sem = threading.Semaphore(n)
            _sem_n = n
        return _sem


def _parse_json_object(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    brace = raw.find("{")
    end = raw.rfind("}")
    if brace < 0 or end <= brace:
        return None
    chunk = raw[brace : end + 1]

    def _try(s: str) -> dict[str, Any] | None:
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            return None
        return obj if isinstance(obj, dict) else None

    # Qwen: value starts with “ instead of ", and nests “…” inside.
    repaired = re.sub(r'(:\s*)[“"]', r'\1"', chunk)
    repaired = (
        repaired.replace("“", "'")
        .replace("”", "'")
        .replace("‘", "'")
        .replace("’", "'")
    )
    for cand in (chunk, repaired):
        obj = _try(cand)
        if obj is not None:
            return obj

    # Last resort: a reasoning preamble may itself contain braces, so the first
    # "{" is not the JSON start. Try every later "{" from the end backwards.
    for i in range(len(raw) - 1, -1, -1):
        if raw[i] != "{":
            continue
        cand = raw[i : raw.rfind("}") + 1]
        obj = _try(cand)
        if obj is not None:
            return obj
        obj = _try(re.sub(r'(:\s*)[“"]', r'\1"', cand).replace("“", "'").replace("”", "'"))
        if obj is not None:
            return obj
    return None


def _normalize_annotation(obj: dict[str, Any], *, model: str, tier: str) -> dict[str, Any]:
    entities_in = obj.get("entities") if isinstance(obj.get("entities"), list) else []
    relations_in = obj.get("relations") if isinstance(obj.get("relations"), list) else []
    keywords_in = obj.get("keywords") if isinstance(obj.get("keywords"), list) else []
    attrs = obj.get("attributes") if isinstance(obj.get("attributes"), dict) else {}
    try:
        confidence = float(obj.get("confidence") or 0)
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))

    entities: list[dict[str, str]] = []
    for row in entities_in[:24]:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        entities.append(
            {
                "name": name[:80],
                "type": str(row.get("type") or "other").strip()[:32] or "other",
            }
        )

    relations: list[dict[str, str]] = []
    for row in relations_in[:24]:
        if not isinstance(row, dict):
            continue
        fr = str(row.get("from") or "").strip()
        to = str(row.get("to") or "").strip()
        if not fr or not to:
            continue
        relations.append(
            {
                "from": fr[:80],
                "to": to[:80],
                "type": str(row.get("type") or "related").strip()[:32] or "related",
            }
        )

    keywords = [str(k).strip()[:40] for k in keywords_in if str(k).strip()][:16]
    summary = str(obj.get("summary") or "").strip()[:400]
    teaching = str(obj.get("teaching_point") or "").strip()[:400]
    ocr_text = str(obj.get("ocr_text") or "").strip()[:1200]
    fig_type = str(obj.get("fig_type") or "other").strip()[:40] or "other"
    contexts_in = obj.get("suitable_contexts") if isinstance(obj.get("suitable_contexts"), list) else []
    prereq_in = (
        obj.get("prerequisite_concepts")
        if isinstance(obj.get("prerequisite_concepts"), list)
        else []
    )
    suitable_contexts = [str(x).strip()[:80] for x in contexts_in if str(x).strip()][:12]
    prerequisite_concepts = [str(x).strip()[:80] for x in prereq_in if str(x).strip()][:12]
    placement = str(obj.get("placement_hint") or "").strip()[:40]
    object_identity = str(obj.get("object_identity") or "").strip()[:160]

    return {
        "model": model,
        "tier": tier,
        "annotated_at": utcnow_iso(),
        "fig_type": fig_type,
        "object_identity": object_identity,
        "summary": summary,
        "entities": entities,
        "attributes": {
            "period": str(attrs.get("period") or "").strip()[:32],
            "indicators": [
                str(x).strip()[:40]
                for x in (attrs.get("indicators") or [])
                if str(x).strip()
            ][:16]
            if isinstance(attrs.get("indicators"), list)
            else [],
            "notes": str(attrs.get("notes") or "").strip()[:200],
        },
        "relations": relations,
        "teaching_point": teaching,
        "suitable_contexts": suitable_contexts,
        "prerequisite_concepts": prerequisite_concepts,
        "placement_hint": placement,
        "keywords": keywords,
        "ocr_text": ocr_text,
        "confidence": confidence,
    }


def _extract_figure_name(*candidates: str) -> str:
    """Best-effort canonical figure name from caption/ocr/context texts."""
    for raw in candidates:
        text = (raw or "").strip()
        if not text:
            continue
        m = _FIG_NAME_PAT.search(text)
        if m:
            fig_id = re.sub(r"\s+", "", m.group(1)).replace("—", "-").replace("–", "-")
            suffix = (m.group(2) or "").strip(" ：:，,。.;；")
            if suffix:
                return f"{fig_id} {suffix[:60]}".strip()
            return fig_id
    for raw in candidates:
        text = (raw or "").strip()
        if text and len(text) >= 4:
            return text[:80]
    return ""


def _is_no_effective_info(vision: dict[str, Any], caption: str, ctx: dict[str, Any]) -> bool:
    summary = str(vision.get("summary") or "").strip()
    teaching = str(vision.get("teaching_point") or "").strip()
    obj = str(vision.get("object_identity") or "").strip()
    ocr = str(vision.get("ocr_text") or "").strip()
    fig_name = str(vision.get("figure_name") or "").strip()
    fig_id = str((ctx or {}).get("figure_id") or "").strip()
    cap = (caption or "").strip()

    # Strong semantic fields exist -> useful.
    if len(teaching) >= 8:
        return False
    if len(summary) >= 12 and len(obj) >= 2:
        return False
    if len(ocr) >= 10:
        return False

    # Name-like signal exists -> keep for now.
    if fig_name or fig_id:
        return False

    # Caption is only weak generic label -> no effective info.
    low_tokens = ("提示", "注意", "思考", "练习", "小结", "目录", "附录", "示意")
    if len(cap) <= 16 and any(tok in cap for tok in low_tokens):
        return True

    # Fully empty semantics.
    return not (summary or teaching or obj or ocr or cap)


def gather_block_context(
    db: Session,
    book_id: UUID,
    block: DocumentBlock,
    *,
    neighbor_chars: int = 600,
) -> dict[str, Any]:
    """Surrounding text + chapter title for vision / retrieval auxiliaries."""
    from backend.models.chapter import Chapter

    chapter_title = ""
    if block.chapter_id:
        ch = db.get(Chapter, block.chapter_id)
        if ch is not None:
            chapter_title = ch.title or ""

    neighbors = list(
        db.scalars(
            select(DocumentBlock)
            .where(
                DocumentBlock.book_id == book_id,
                DocumentBlock.block_type != BlockType.IMAGE.value,
                DocumentBlock.page_number == block.page_number,
            )
            .order_by(DocumentBlock.order_index.asc())
            .limit(40)
        ).all()
    )
    # Prefer same-page non-image blocks; fall back to order neighbors.
    if not neighbors:
        neighbors = list(
            db.scalars(
                select(DocumentBlock)
                .where(
                    DocumentBlock.book_id == book_id,
                    DocumentBlock.block_type != BlockType.IMAGE.value,
                    DocumentBlock.order_index >= max(0, (block.order_index or 0) - 8),
                    DocumentBlock.order_index <= (block.order_index or 0) + 8,
                )
                .order_by(DocumentBlock.order_index.asc())
                .limit(16)
            ).all()
        )

    before: list[str] = []
    after: list[str] = []
    for nb in neighbors:
        text = (nb.content or "").strip()
        if len(text) < 8:
            continue
        if (nb.order_index or 0) <= (block.order_index or 0):
            before.append(text)
        else:
            after.append(text)
    before_txt = "\n".join(before)[-neighbor_chars:]
    after_txt = "\n".join(after)[:neighbor_chars]
    meta = dict(block.source_metadata or {})
    teaching_aux = meta.get("teaching_aux") if isinstance(meta.get("teaching_aux"), dict) else {}
    return {
        "chapter_title": chapter_title,
        "page_number": block.page_number,
        "figure_id": (teaching_aux.get("figure_id") or meta.get("figure_id") or ""),
        "figure_title": (teaching_aux.get("figure_title") or meta.get("caption_text") or ""),
        "before_text": before_txt,
        "after_text": after_txt,
    }


def _maybe_downscale(image_bytes: bytes, content_type: str) -> tuple[bytes, str]:
    """Shrink oversized scans to save VRAM; falls back to original on failure."""
    max_edge = int(get_settings().vision_max_image_edge or 1280)
    if max_edge <= 0 or len(image_bytes) < 200_000:
        return image_bytes, content_type
    try:
        from PIL import Image  # type: ignore
    except Exception:
        return image_bytes, content_type
    try:
        img = Image.open(io.BytesIO(image_bytes))
        img.load()
        w, h = img.size
        if max(w, h) <= max_edge:
            return image_bytes, content_type
        scale = max_edge / float(max(w, h))
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        resized = img.resize((nw, nh))
        if resized.mode not in ("RGB", "L"):
            resized = resized.convert("RGB")
        buf = io.BytesIO()
        resized.save(buf, format="JPEG", quality=85, optimize=True)
        return buf.getvalue(), "image/jpeg"
    except Exception as exc:  # noqa: BLE001
        logger.debug("vision downscale skipped: %s", exc)
        return image_bytes, content_type


def _read_image_bytes(db: Session, book_id: UUID, block_id: UUID) -> tuple[bytes, str]:
    payload, content_type, _filename = open_book_image(db, book_id, block_id)
    try:
        if hasattr(payload, "read"):
            raw = payload.read()
        else:
            raw = bytes(payload)
    finally:
        close = getattr(payload, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
        release = getattr(payload, "release_conn", None)
        if callable(release):
            try:
                release()
            except Exception:
                pass
    if not raw:
        raise DocumentNotFoundError(f"empty image bytes for block {block_id}")
    return _maybe_downscale(raw, content_type or "image/jpeg")


def resolve_model(tier: VisionTier) -> str:
    from backend.services.model_router import vision_model_chain

    chain = vision_model_chain("complex" if tier == "complex" else "batch")
    if chain:
        return chain[0]
    settings = get_settings()
    if tier == "complex":
        return settings.vision_complex_model
    return settings.vision_batch_model


def resolve_model_chain(tier: VisionTier) -> list[str]:
    from backend.services.model_router import vision_model_chain

    chain = vision_model_chain("complex" if tier == "complex" else "batch")
    if chain:
        return chain
    return [resolve_model(tier)]


def vision_record(meta: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(meta, dict):
        return None
    vision = meta.get(VISION_META_KEY)
    return vision if isinstance(vision, dict) else None


def vision_from_meta(meta: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return a successful annotation (has summary, not skipped)."""
    vision = vision_record(meta)
    if not vision or vision.get("skipped"):
        return None
    return vision if vision.get("summary") else None


def vision_is_processed(meta: dict[str, Any] | None) -> bool:
    """True if already annotated or deliberately ignored as trivial."""
    vision = vision_record(meta)
    if not vision:
        return False
    if vision.get("skipped"):
        return True
    return bool(vision.get("summary"))


def _persist_vision(db: Session, block: DocumentBlock, vision: dict[str, Any]) -> dict[str, Any]:
    from sqlalchemy.orm.attributes import flag_modified

    meta = dict(block.source_metadata or {})
    meta[VISION_META_KEY] = vision
    # Successful annotate clears prior fail streak.
    meta.pop(VISION_FAIL_KEY, None)
    block.source_metadata = meta
    db.add(block)
    try:
        flag_modified(block, "source_metadata")
    except Exception:  # noqa: BLE001
        pass
    db.commit()
    db.refresh(block)
    return vision


def vision_fail_record(meta: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(meta, dict):
        return None
    fail = meta.get(VISION_FAIL_KEY)
    return fail if isinstance(fail, dict) else None


def record_vision_fail(
    db: Session,
    block: DocumentBlock,
    *,
    tier: str,
    error: str,
    model: str | None = None,
) -> dict[str, Any]:
    """Bump per-block vision retry counter (persisted for ops queue UI)."""
    from sqlalchemy.orm.attributes import flag_modified

    meta = dict(block.source_metadata or {})
    prev = vision_fail_record(meta) or {}
    try:
        prev_count = int(prev.get("retry_count") or 0)
    except (TypeError, ValueError):
        prev_count = 0
    fail = {
        "retry_count": prev_count + 1,
        "last_error": str(error or "")[:500],
        "last_tier": tier,
        "last_model": model
        or resolve_model("complex" if tier == "complex" else "batch"),
        "last_at": utcnow_iso(),
    }
    meta[VISION_FAIL_KEY] = fail
    block.source_metadata = meta
    db.add(block)
    try:
        flag_modified(block, "source_metadata")
    except Exception:  # noqa: BLE001
        pass
    db.commit()
    db.refresh(block)
    return fail


def annotate_image_block(
    db: Session,
    book_id: UUID,
    block_id: UUID,
    *,
    tier: VisionTier = "batch",
    force: bool = False,
    client: VlmClient | None = None,
) -> dict[str, Any]:
    """Annotate one IMAGE block; persist under source_metadata.vision."""
    from backend.services.chapter_gate import require_chapter_split_confirmed
    from backend.services.images_gate import require_images_extract_confirmed

    settings = get_settings()
    if not settings.vision_enabled:
        raise VlmError("vision annotate disabled (VISION_ENABLED=false)")
    assert_gpu_safe_for_vision()

    book = get_active_book(db, book_id)
    require_chapter_split_confirmed(book, action="视觉批注")
    require_images_extract_confirmed(book, action="视觉批注")
    block = db.scalar(
        select(DocumentBlock).where(
            DocumentBlock.id == block_id,
            DocumentBlock.book_id == book_id,
            DocumentBlock.block_type == BlockType.IMAGE.value,
        )
    )
    if block is None:
        raise DocumentNotFoundError(f"image block {block_id} not found")

    meta = dict(block.source_metadata or {})
    if vision_is_processed(meta) and not force:
        existing = vision_record(meta) or {}
        return {
            "block_id": str(block.id),
            "skipped": True,
            "ignored": bool(existing.get("skipped")),
            "vision": existing if existing.get("skipped") else vision_from_meta(meta),
        }

    caption = caption_for_image_block(block) or ""
    image_bytes, mime = _read_image_bytes(db, book_id, block.id)
    content_hash = ""
    meta_hash = meta.get("content_hash")
    if isinstance(meta_hash, str) and meta_hash.strip():
        content_hash = meta_hash.strip()
    else:
        import hashlib

        content_hash = f"sha256:{hashlib.sha256(image_bytes).hexdigest()}"
        meta["content_hash"] = content_hash
        block.source_metadata = meta
        db.add(block)
        db.commit()

    models = resolve_model_chain(tier)
    model = models[0]
    if not force:
        from backend.services.vision_cache import get_cached_vision

        for cand in models:
            cached = get_cached_vision(content_hash=content_hash, model=cand, tier=tier)
            if cached and (cached.get("summary") or cached.get("skipped")):
                cached = dict(cached)
                cached["from_cache"] = True
                _persist_vision(db, block, cached)
                return {
                    "block_id": str(block.id),
                    "skipped": False,
                    "ignored": bool(cached.get("skipped")),
                    "cached": True,
                    "vision": cached if cached.get("skipped") else vision_from_meta(cached) or cached,
                }

    if settings.vision_skip_trivial:
        trivial, reason, metrics = assess_trivial_figure(image_bytes, caption)
        if trivial:
            vision = {
                "skipped": True,
                "skip_reason": reason,
                "annotated_at": utcnow_iso(),
                "content_hash": content_hash,
                "model": model,
                "tier": tier,
                "metrics": {
                    k: metrics[k]
                    for k in ("w", "h", "area", "min_edge", "aspect", "ink_ratio", "ink_fill", "bytes")
                    if k in metrics
                },
            }
            _persist_vision(db, block, vision)
            try:
                from backend.services.vision_cache import set_cached_vision

                set_cached_vision(
                    content_hash=content_hash, model=model, tier=tier, vision=vision
                )
            except Exception:  # noqa: BLE001
                pass
            logger.info(
                "vision ignore trivial book=%s block=%s reason=%s metrics=%s",
                book_id,
                block_id,
                reason,
                vision.get("metrics"),
            )
            return {
                "block_id": str(block.id),
                "skipped": True,
                "ignored": True,
                "vision": vision,
            }

    vlm = client or get_vlm_client()
    ctx = gather_block_context(db, book_id, block)
    user_text = (
        f"图名/题注：{caption or ctx.get('figure_title') or '（无）'}\n"
        f"图号：{ctx.get('figure_id') or '（无）'}\n"
        f"章节：{ctx.get('chapter_title') or '（未知）'}\n"
        f"页码：{block.page_number if block.page_number is not None else '未知'}\n"
        f"前文摘录：\n{(ctx.get('before_text') or '（无）')}\n"
        f"后文摘录：\n{(ctx.get('after_text') or '（无）')}\n"
        "请结合上下文判断画面具体对象（股票/软件/指标/形态/UI等），"
        "填 object_identity 与 summary，并输出符合 schema 的 JSON。"
    )

    parsed: dict[str, Any] | None = None
    last_raw = ""
    result = None
    model_errors: list[str] = []
    # Ordered model failover; each model gets one content retry for non-JSON.
    for model in models:
        for attempt in range(2):
            try:
                with _semaphore():
                    result = vlm.chat(
                        model=model,
                        system=ANNOTATE_SYSTEM,
                        user_text=user_text,
                        image_bytes=image_bytes,
                        image_mime=mime,
                        temperature=0.1 if attempt == 0 else 0.0,
                        max_tokens=2500 if attempt == 0 else 3500,
                    )
            except Exception as exc:  # noqa: BLE001
                model_errors.append(f"{model}: {exc}")
                logger.warning(
                    "vision model fail book=%s block=%s model=%s: %s",
                    book_id,
                    block_id,
                    model,
                    exc,
                )
                break
            last_raw = result.content or ""
            parsed = _parse_json_object(last_raw)
            if parsed:
                break
            logger.warning(
                "vision non-JSON book=%s block=%s model=%s attempt=%s len=%s head=%r",
                book_id,
                block_id,
                model,
                attempt + 1,
                len(last_raw),
                last_raw[:120],
            )
        if parsed:
            break
        model_errors.append(f"{model}: non-JSON")
    if not parsed or result is None:
        detail = "; ".join(model_errors[-5:]) or last_raw[:400]
        raise VlmError(f"VLM returned non-JSON / exhausted: {detail}")

    vision = _normalize_annotation(parsed, model=result.model or model, tier=tier)
    if caption and not vision.get("summary"):
        vision["summary"] = caption[:400]
    # Canonical figure name for downstream display/filtering.
    figure_name = _extract_figure_name(
        caption,
        str(vision.get("ocr_text") or ""),
        str(vision.get("summary") or ""),
        str(ctx.get("figure_title") or ""),
        str(ctx.get("figure_id") or ""),
    )
    if figure_name:
        vision["figure_name"] = figure_name
    vision["skipped"] = False
    vision["context"] = {
        "chapter_title": ctx.get("chapter_title") or "",
        "figure_id": ctx.get("figure_id") or "",
        "figure_title": ctx.get("figure_title") or caption or "",
        "page_number": block.page_number,
        "before_text": (ctx.get("before_text") or "")[:400],
        "after_text": (ctx.get("after_text") or "")[:400],
    }
    vision["content_hash"] = content_hash
    vision["from_cache"] = False
    if _is_no_effective_info(vision, caption, ctx):
        vision["skipped"] = True
        vision["skip_reason"] = "no_effective_info"
        vision["low_value"] = True
        # keep raw context for traceability
        logger.info(
            "vision mark low-value book=%s block=%s reason=no_effective_info caption=%r",
            book_id,
            block_id,
            (caption or "")[:80],
        )
    _persist_vision(db, block, vision)
    try:
        from backend.services.vision_cache import set_cached_vision

        set_cached_vision(
            content_hash=content_hash,
            model=result.model or model,
            tier=tier,
            vision=vision,
        )
    except Exception:  # noqa: BLE001
        pass
    return {"block_id": str(block.id), "skipped": False, "ignored": False, "vision": vision}


def _vision_missing_sql_clause():
    """SQL: IMAGE not yet annotated and not deliberately skipped."""
    from sqlalchemy import text

    # Mirrors vision_is_processed(): skipped OR non-empty summary ⇒ done.
    return text(
        """
        (
          source_metadata IS NULL
          OR NOT (source_metadata ? 'vision')
          OR (
            COALESCE(source_metadata->'vision'->>'skipped', 'false')
              NOT IN ('true', 'True')
            AND COALESCE(source_metadata->'vision'->>'summary', '') = ''
          )
        )
        """
    )


def annotate_book_images(
    db: Session,
    book_id: UUID,
    *,
    tier: VisionTier = "batch",
    force: bool = False,
    limit: int = 200,
    chapter_ids: list[UUID] | None = None,
    only_missing: bool = True,
) -> dict[str, Any]:
    """Batch-annotate IMAGE blocks for a book (sequential; VLM concurrency gated).

    Each image call gathers chapter/page neighbor text via ``gather_block_context``.
    When ``only_missing``, the SQL filter selects unfinished blocks first so a
    modest ``limit`` still drains the backlog instead of re-scanning done pages.
    Failed figures (``vision_fail.retry_count``) are ordered last so retries do
    not block never-tried images.
    """
    from backend.services.book_images import is_image_discarded, not_discarded_sql_filter
    from backend.services.chapter_gate import require_chapter_split_confirmed
    from backend.services.images_gate import require_images_extract_confirmed

    assert_gpu_safe_for_vision()
    book = get_active_book(db, book_id)
    require_chapter_split_confirmed(book, action="视觉批注")
    require_images_extract_confirmed(book, action="视觉批注")

    filters = [
        DocumentBlock.book_id == book_id,
        DocumentBlock.block_type == BlockType.IMAGE.value,
        not_discarded_sql_filter(),
    ]
    if chapter_ids:
        from backend.services.document import block_belongs_to_chapters

        filters.append(block_belongs_to_chapters(list(chapter_ids)))
    if only_missing and not force:
        filters.append(_vision_missing_sql_clause())
    # Cap per task keeps Celery jobs finite; filler script re-enqueues remainder.
    # Never-failed / low-retry figures first; previously failed go to the end so
    # one bad image cannot starve the rest of the book.
    cap = max(1, min(int(limit), 800))
    from sqlalchemy import text as sql_text

    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(*filters)
            .order_by(
                sql_text(
                    "COALESCE((source_metadata->'vision_fail'->>'retry_count')::int, 0) ASC"
                ),
                DocumentBlock.page_number.asc().nullslast(),
                DocumentBlock.order_index.asc(),
            )
            .limit(cap)
        ).all()
    )

    client = get_vlm_client()
    ok = skipped = ignored = failed = 0
    errors: list[dict[str, str]] = []
    for block in blocks:
        if is_image_discarded(block):
            ignored += 1
            continue
        meta = dict(block.source_metadata or {})
        if only_missing and not force and vision_is_processed(meta):
            if (vision_record(meta) or {}).get("skipped"):
                ignored += 1
            else:
                skipped += 1
            continue
        try:
            out = annotate_image_block(
                db,
                book_id,
                block.id,
                tier=tier,
                force=force,
                client=client,
            )
            if out.get("ignored"):
                ignored += 1
            elif out.get("skipped"):
                skipped += 1
            else:
                ok += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            errors.append({"block_id": str(block.id), "error": str(exc)[:300]})
            logger.warning("vision annotate failed book=%s block=%s: %s", book_id, block.id, exc)
            try:
                db.rollback()
            except Exception:
                pass
            try:
                block2 = db.get(DocumentBlock, block.id)
                if block2 is not None:
                    record_vision_fail(
                        db,
                        block2,
                        tier=tier,
                        error=str(exc),
                        model=resolve_model(tier),
                    )
            except Exception:  # noqa: BLE001
                try:
                    db.rollback()
                except Exception:
                    pass

    return {
        "book_id": str(book_id),
        "tier": tier,
        "model": resolve_model(tier),
        "total_candidates": len(blocks),
        "annotated": ok,
        "skipped": skipped,
        "ignored": ignored,
        "failed": failed,
        "errors": errors[:20],
        "context": "gather_block_context(chapter+page neighbors) per image",
    }


def vision_fields_for_serialize(block: DocumentBlock) -> dict[str, Any]:
    meta = dict(block.source_metadata or {})
    record = vision_record(meta)
    empty = {
        "vision": None,
        "vision_summary": None,
        "vision_keywords": [],
        "figure_name": None,
        "object_identity": None,
        "teaching_point": None,
        "suitable_contexts": [],
        "prerequisite_concepts": [],
        "placement_hint": None,
        "vision_skipped": False,
        "vision_skip_reason": None,
    }
    if not record:
        return empty
    if record.get("skipped"):
        return {
            **empty,
            "vision": record,
            "vision_skipped": True,
            "vision_skip_reason": record.get("skip_reason"),
        }
    vision = vision_from_meta(meta)
    if not vision:
        return empty
    return {
        "vision": vision,
        "vision_summary": vision.get("summary") or vision.get("teaching_point"),
        "vision_keywords": list(vision.get("keywords") or []),
        "figure_name": vision.get("figure_name") or None,
        "object_identity": vision.get("object_identity") or None,
        "teaching_point": vision.get("teaching_point"),
        "suitable_contexts": list(vision.get("suitable_contexts") or []),
        "prerequisite_concepts": list(vision.get("prerequisite_concepts") or []),
        "placement_hint": vision.get("placement_hint"),
        "vision_skipped": False,
        "vision_skip_reason": None,
    }
