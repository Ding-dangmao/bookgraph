"""V2 knowledge-unit enrichment: queue + model RR + bounded concurrency."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.adapters.docling_graph.enrich_templates import EntityEnrichment
from backend.core.config import get_settings
from backend.core.enums import (
    KnowledgeOrigin,
    LearningDependencyType,
    ReviewStatus,
)
from backend.models.graph import (
    Entity,
    EntityBook,
    Evidence,
    GraphRun,
    KnowledgeUnit,
    LearningDependency,
    Relation,
)

logger = logging.getLogger(__name__)


def _litellm_model_name(provider: str, model: str) -> str:
    provider = (provider or "deepseek").strip().lower()
    model = (model or "deepseek-v4-flash").strip()
    if "/" in model:
        return model
    if provider == "deepseek":
        return f"deepseek/{model}"
    if provider == "openai":
        return model
    return f"{provider}/{model}"


def _ensure_llm_env() -> tuple[str, str]:
    settings = get_settings()
    provider = (settings.docling_graph_provider or "deepseek").strip().lower()
    model = (settings.docling_graph_model or "deepseek-v4-flash").strip()
    if provider == "deepseek":
        key = settings.deepseek_api_key or settings.openai_api_key
        if key:
            os.environ["DEEPSEEK_API_KEY"] = key
    elif settings.openai_api_key:
        os.environ.setdefault("OPENAI_API_KEY", settings.openai_api_key)
    return provider, model


def _parse_enrichment(content: str) -> EntityEnrichment:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    brace = text.find("{")
    if brace > 0:
        text = text[brace:]
    end = text.rfind("}")
    if end >= 0:
        text = text[: end + 1]
    raw = json.loads(text)
    # LLM often returns prerequisites as plain strings; coerce to objects.
    prereqs = raw.get("prerequisites") or []
    coerced: list[dict[str, Any]] = []
    for item in prereqs:
        if isinstance(item, str):
            name = item.strip()
            if name:
                coerced.append({"target_name": name})
        elif isinstance(item, dict):
            if "target_name" not in item and item.get("name"):
                item = {**item, "target_name": item["name"]}
            coerced.append(item)
    raw["prerequisites"] = coerced
    return EntityEnrichment.model_validate(raw)


def _quote_supported(content: str, quotes: list[str]) -> bool:
    if not content or not quotes:
        return False
    lowered = content.lower()
    for q in quotes:
        frag = (q or "").strip().lower()
        if len(frag) >= 8 and frag[:40] in lowered:
            return True
        tokens = [t for t in re.findall(r"[\w\u4e00-\u9fff]{2,}", content.lower())][:6]
        if tokens and all(t in frag for t in tokens[:3]):
            return True
    return False


_ENRICH_SYSTEM = (
    "You enrich a textbook knowledge entity into structured learning units. "
    "Return ONLY JSON with keys: units, prerequisites. "
    "units items: {unit_type, title, content, difficulty, grounded_in_source}. "
    "unit_type must be one of: definition, principle, purpose, parameter, "
    "example, common_mistake, prerequisite_note. "
    "prerequisites items MUST be objects: {target_name, reason}, not strings. "
    "Set grounded_in_source=true ONLY when content is directly supported by "
    "the provided evidence quotes; otherwise false (llm_supplemented). "
    "Never invent verbatim textbook quotes. Keep Chinese if the source is Chinese."
)


@dataclass
class EnrichJob:
    entity_id: UUID
    name: str
    entity_type: str
    description: str
    aliases: list[str]
    domain: str
    quotes: list[str]
    neighbor_names: list[str]
    attempts: int = 0
    tried_models: set[str] = field(default_factory=set)


def _build_messages(job: EnrichJob) -> list[dict[str, str]]:
    user = (
        f"Entity name: {job.name}\n"
        f"Type: {job.entity_type}\n"
        f"Description: {job.description}\n"
        f"Aliases: {', '.join(job.aliases)}\n"
        f"Domain: {job.domain}\n"
        f"Neighbor entities: {', '.join(job.neighbor_names[:20])}\n"
        f"Evidence quotes:\n"
        + "\n".join(f"- {q[:400]}" for q in job.quotes[:8])
        + "\n\nProduce 3-6 useful units and optional prerequisites."
    )
    return [
        {"role": "system", "content": _ENRICH_SYSTEM},
        {"role": "user", "content": user},
    ]


def _run_enrich_attempt(job: EnrichJob, model: str) -> tuple[EntityEnrichment, str]:
    """Single model attempt. Raises on failure (caller requeues with next model)."""
    from backend.services.model_router import RetryableModelError, chat_one_model

    messages = _build_messages(job)
    try:
        content = chat_one_model(
            model,
            messages,
            temperature=0.2,
            max_tokens=2048,
            response_format={"type": "json_object"},
            timeout=90.0,
        )
        return _parse_enrichment(content or "{}"), model
    except RetryableModelError:
        # Network / 429 / 5xx → requeue for a different model.
        raise
    except Exception:
        # JSON / response_format quirks: one plain retry on the same model.
        content = chat_one_model(
            model,
            messages,
            temperature=0.2,
            max_tokens=2048,
            response_format=None,
            timeout=90.0,
        )
        return _parse_enrichment(content or "{}"), model


def _persist_entity_enrichment(
    db: Session,
    *,
    book_id: UUID,
    entity: Entity,
    enrichment: EntityEnrichment,
    quotes: list[str],
    name_index: dict[str, Entity],
    graph_run_id: UUID | None,
) -> tuple[int, int]:
    units_created = 0
    deps_created = 0

    existing_units = list(
        db.scalars(select(KnowledgeUnit).where(KnowledgeUnit.entity_id == entity.id)).all()
    )
    for u in existing_units:
        db.delete(u)
    db.flush()

    for unit in enrichment.units:
        grounded = bool(unit.grounded_in_source) and _quote_supported(unit.content, quotes)
        origin = (
            KnowledgeOrigin.SOURCE_BASED.value
            if grounded
            else KnowledgeOrigin.LLM_SUPPLEMENTED.value
        )
        if origin == KnowledgeOrigin.SOURCE_BASED.value and not quotes:
            origin = KnowledgeOrigin.LLM_SUPPLEMENTED.value
        row = KnowledgeUnit(
            entity_id=entity.id,
            unit_type=str(unit.unit_type),
            title=unit.title,
            content=unit.content.strip(),
            difficulty=unit.difficulty,
            origin=origin,
            review_status=ReviewStatus.PENDING.value,
            confidence=0.85 if grounded else 0.55,
            extraction_run_id=graph_run_id or entity.extraction_run_id,
        )
        if not row.content:
            continue
        db.add(row)
        units_created += 1

    for hint in enrichment.prerequisites:
        target = name_index.get((hint.target_name or "").strip().lower())
        if target is None or target.id == entity.id:
            continue
        exists = db.scalar(
            select(LearningDependency.id)
            .where(
                LearningDependency.source_entity_id == entity.id,
                LearningDependency.target_entity_id == target.id,
                LearningDependency.dependency_type
                == LearningDependencyType.REQUIRES_BEFORE.value,
                LearningDependency.book_id == book_id,
            )
            .limit(1)
        )
        if exists:
            continue
        db.add(
            LearningDependency(
                source_entity_id=entity.id,
                target_entity_id=target.id,
                dependency_type=LearningDependencyType.REQUIRES_BEFORE.value,
                origin=KnowledgeOrigin.GRAPH_INFERRED.value,
                review_status=ReviewStatus.PENDING.value,
                confidence=0.5,
                description=hint.reason,
                book_id=book_id,
                extraction_run_id=graph_run_id or entity.extraction_run_id,
            )
        )
        deps_created += 1

    db.flush()
    return units_created, deps_created


def enrich_book_knowledge(
    db: Session,
    *,
    book_id: UUID,
    graph_run_id: UUID | None = None,
    max_entities: int = 40,
    min_confidence: float = 0.4,
) -> dict[str, Any]:
    """Queue-based enrich: RR model pick, fail→requeue, modest concurrency."""
    from backend.services.model_router import ensure_llm_ready_for_slot, pick_rr_model
    from backend.services.model_routes import resolve_model_chain

    chain = resolve_model_chain("graph_enrich")

    if not ensure_llm_ready_for_slot("graph_enrich"):
        return {
            "units": 0,
            "learning_dependencies": 0,
            "enriched_entities": 0,
            "failed_entities": 0,
            "requeues": 0,
        }

    entity_ids = list(
        db.scalars(select(EntityBook.entity_id).where(EntityBook.book_id == book_id)).all()
    )
    if not entity_ids:
        return {"units": 0, "learning_dependencies": 0, "enriched_entities": 0}

    entities = list(
        db.scalars(
            select(Entity)
            .where(Entity.id.in_(entity_ids))
            .order_by(Entity.confidence.desc().nullslast(), Entity.name.asc())
        ).all()
    )
    entities = [
        e
        for e in entities
        if e.has_evidence or (e.confidence is not None and e.confidence >= min_confidence)
    ][:max_entities]
    if not entities:
        return {"units": 0, "learning_dependencies": 0, "enriched_entities": 0}

    entity_by_id = {e.id: e for e in entities}
    all_book_entities = list(
        db.scalars(select(Entity).where(Entity.id.in_(entity_ids))).all()
    )
    name_index = {e.name.lower(): e for e in all_book_entities}
    for e in all_book_entities:
        for alias in e.aliases or []:
            name_index[str(alias).lower()] = e

    # Prefetch quotes + neighbors on main thread (session-safe).
    queue: list[EnrichJob] = []
    for entity in entities:
        quotes = [
            ev.quote
            for ev in db.scalars(
                select(Evidence).where(
                    Evidence.entity_id == entity.id, Evidence.book_id == book_id
                )
            ).all()
            if ev.quote
        ]
        rels = list(
            db.scalars(
                select(Relation).where(
                    (Relation.source_id == entity.id) | (Relation.target_id == entity.id)
                )
            ).all()
        )
        neighbor_ids = ({r.target_id for r in rels} | {r.source_id for r in rels}) - {
            entity.id
        }
        neighbors = (
            list(db.scalars(select(Entity).where(Entity.id.in_(neighbor_ids))).all())
            if neighbor_ids
            else []
        )
        queue.append(
            EnrichJob(
                entity_id=entity.id,
                name=entity.name,
                entity_type=entity.entity_type,
                description=entity.description or "",
                aliases=list(entity.aliases or []),
                domain=entity.domain or "",
                quotes=quotes,
                neighbor_names=[n.name for n in neighbors],
            )
        )

    settings = get_settings()
    workers = max(1, min(int(settings.enrich_llm_concurrency or 3), 6))
    gap_sec = max(0.0, int(settings.enrich_llm_gap_ms or 400) / 1000.0)
    chain_len = max(1, len(chain or ["x"]))
    max_attempts = int(settings.enrich_max_attempts_per_entity or 0) or (chain_len * 2)

    units_created = 0
    deps_created = 0
    enriched = 0
    failed = 0
    requeues = 0
    last_submit = 0.0

    logger.info(
        "enrich queue start book=%s jobs=%s workers=%s gap_ms=%s max_attempts=%s models=%s",
        book_id,
        len(queue),
        workers,
        int(gap_sec * 1000),
        max_attempts,
        chain_len,
    )

    pending = list(queue)
    in_flight: dict[Future, tuple[EnrichJob, str]] = {}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        while pending or in_flight:
            # Fill worker slots from queue.
            while pending and len(in_flight) < workers:
                job = pending.pop(0)
                model = pick_rr_model("graph_enrich", exclude=job.tried_models)
                if model is None:
                    failed += 1
                    logger.warning(
                        "enrich drop entity=%s name=%s tried=%s",
                        job.entity_id,
                        job.name,
                        sorted(job.tried_models),
                    )
                    continue
                now = time.monotonic()
                wait_for = gap_sec - (now - last_submit)
                if wait_for > 0:
                    time.sleep(wait_for)
                last_submit = time.monotonic()
                fut = pool.submit(_run_enrich_attempt, job, model)
                in_flight[fut] = (job, model)

            if not in_flight:
                break

            done, _ = wait(set(in_flight.keys()), return_when=FIRST_COMPLETED, timeout=120.0)
            if not done:
                # Still running; loop again (timeout just yields control).
                continue

            for fut in done:
                job, model = in_flight.pop(fut)
                try:
                    enrichment, used_model = fut.result()
                except Exception as exc:  # noqa: BLE001
                    job.tried_models.add(model)
                    job.attempts += 1
                    if job.attempts < max_attempts:
                        requeues += 1
                        pending.append(job)
                        logger.warning(
                            "enrich requeue entity=%s name=%s model=%s attempt=%s/%s err=%s",
                            job.entity_id,
                            job.name,
                            model,
                            job.attempts,
                            max_attempts,
                            str(exc)[:180],
                        )
                    else:
                        failed += 1
                        logger.warning(
                            "enrich give-up entity=%s name=%s after %s attempts last=%s err=%s",
                            job.entity_id,
                            job.name,
                            job.attempts,
                            model,
                            str(exc)[:180],
                        )
                    continue

                entity = entity_by_id.get(job.entity_id)
                if entity is None:
                    failed += 1
                    continue
                try:
                    u, d = _persist_entity_enrichment(
                        db,
                        book_id=book_id,
                        entity=entity,
                        enrichment=enrichment,
                        quotes=job.quotes,
                        name_index=name_index,
                        graph_run_id=graph_run_id,
                    )
                    units_created += u
                    deps_created += d
                    enriched += 1
                    # Commit per entity so cancel/kill keeps progress.
                    db.commit()
                    logger.info(
                        "enrich ok entity=%s name=%s model=%s units+=%s deps+=%s "
                        "progress=%s/%s",
                        job.entity_id,
                        job.name,
                        used_model,
                        u,
                        d,
                        enriched,
                        len(queue),
                    )
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    job.tried_models.add(model)
                    job.attempts += 1
                    if job.attempts < max_attempts:
                        requeues += 1
                        pending.append(job)
                        logger.warning(
                            "enrich persist fail → requeue entity=%s: %s",
                            job.entity_id,
                            exc,
                        )
                    else:
                        failed += 1

    if graph_run_id:
        run = db.get(GraphRun, graph_run_id)
        if run is not None:
            stages = dict((run.params or {}).get("stages") or {})
            stages["enrich"] = "done"
            run.params = {
                **(run.params or {}),
                "stages": stages,
                "enrich_stats": {
                    "units": units_created,
                    "learning_dependencies": deps_created,
                    "enriched_entities": enriched,
                    "failed_entities": failed,
                    "requeues": requeues,
                    "workers": workers,
                    "gap_ms": int(gap_sec * 1000),
                },
            }
            db.add(run)
            db.flush()

    return {
        "units": units_created,
        "learning_dependencies": deps_created,
        "enriched_entities": enriched,
        "failed_entities": failed,
        "requeues": requeues,
        "queued": len(queue),
        "workers": workers,
    }
