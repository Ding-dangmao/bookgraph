"""Celery task: extract knowledge graph via Docling-Graph + V2 enrich."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select

from backend.adapters.docling_graph.client import (
    DoclingGraphError,
    get_docling_graph_client,
)
from backend.core.database import SessionLocal
from backend.core.enums import TaskStatus
from backend.models.graph import Entity, EntityBook
from backend.models.task import ParseTask
from backend.services.document import build_unified_document
from backend.services.graph_persist import persist_extraction, persist_relations_only
from backend.services.summarize_pipeline import summarize_book_full
from backend.services.knowledge_enrich import enrich_book_knowledge
from backend.services.parse import update_task_progress
from backend.workers.celery_app import celery_app


def _load_book_entities(db, book_id: UUID) -> list[dict]:
    rows = list(
        db.scalars(
            select(Entity)
            .join(EntityBook, EntityBook.entity_id == Entity.id)
            .where(EntityBook.book_id == book_id)
            .order_by(Entity.name.asc())
        ).all()
    )
    out: list[dict] = []
    for e in rows:
        out.append(
            {
                "name": e.name,
                "entity_type": e.entity_type,
                "description": e.description,
                "aliases": list(e.aliases or []),
                "domain": e.domain,
            }
        )
    return out


@celery_app.task(name="bookgraph.extract_graph", bind=True)
def extract_graph(self, extract_task_id: str) -> dict:
    task_uuid = UUID(extract_task_id)
    db = SessionLocal()

    try:
        task = db.get(ParseTask, task_uuid)
        if task is None:
            return {"ok": False, "error": "extract task not found"}
        if task.status == TaskStatus.CANCELLED.value:
            return {"ok": False, "error": "cancelled"}

        options = dict(task.params or {})
        relations_only = str(options.get("mode") or "").strip().lower() in {
            "relations_only",
            "relations",
            "rel_only",
        }

        update_task_progress(
            db,
            task_uuid,
            status=TaskStatus.EXTRACTING.value,
            stage="prepare",
            progress=5,
            log_message=(
                "loading unified document (relations-only)"
                if relations_only
                else "loading unified document"
            ),
        )

        doc = build_unified_document(db, task.book_id)
        payload = doc.model_dump(mode="json")

        client = get_docling_graph_client()
        if not client.health():
            raise DoclingGraphError(
                "Docling-Graph LLM is not configured; set DEEPSEEK_API_KEY"
            )

        if relations_only:
            entities = _load_book_entities(db, task.book_id)
            if not entities:
                raise DoclingGraphError(
                    "relations-only extract requires existing entities in DB"
                )
            # Relation prompt: entities + only the blocks where entities occur.
            # Never feed the whole book — 600KB+ prompts make small models
            # silently truncate and return a handful of edges.
            from backend.services.relation_context import build_relation_context

            ctx = build_relation_context(db, task.book_id, entities)
            options = {
                **options,
                "relation_context": ctx["text"],
                "relation_context_stats": ctx["stats"],
            }
            update_task_progress(
                db,
                task_uuid,
                stage="extract_relations",
                progress=20,
                log_message=(
                    f"running relation extract over {len(entities)} fixed entities "
                    f"ctx_blocks={ctx['stats'].get('blocks')} ctx_chars={ctx['stats'].get('chars')}"
                ),
            )
            result = client.extract_relations(
                payload, entities, schema_version="v2", options=options
            )
            update_task_progress(
                db,
                task_uuid,
                stage="persist",
                progress=70,
                engine_version=result.get("engine_version"),
                log_message=(
                    f"relations-only edges={len(result.get('edges') or [])} "
                    f"model={(result.get('meta') or {}).get('relation_model')}"
                ),
            )
            stats = persist_relations_only(
                db,
                book_id=task.book_id,
                extract_result=result,
                engine_version=result.get("engine_version"),
                params={"task_id": extract_task_id, **(result.get("meta") or {})},
            )
            db.commit()
            update_task_progress(
                db,
                task_uuid,
                status=TaskStatus.COMPLETED.value,
                stage="done",
                progress=100,
                params_patch={"persist_stats": stats, "mode": "relations_only"},
                log_message=(
                    f"relations-only done entities_kept={stats.get('entities')} "
                    f"matched={stats.get('entities_matched')} "
                    f"relations={stats.get('relations')} evidence={stats.get('evidence')}"
                ),
            )
            return {
                "ok": True,
                "extract_task_id": extract_task_id,
                "mode": "relations_only",
                "stats": stats,
            }

        update_task_progress(
            db,
            task_uuid,
            stage="extract",
            progress=20,
            log_message="running Docling-Graph extraction",
        )

        # Phase 1 extracts entities inside the client; relations then get a
        # compact context built from those very entities (blocks they appear in).
        book_id = task.book_id

        def _relation_context_builder(ents: list[dict]) -> str:
            from backend.core.database import SessionLocal as _SessionLocal
            from backend.services.relation_context import build_relation_context as _build

            _db = _SessionLocal()
            try:
                return _build(_db, book_id, ents)["text"]
            finally:
                _db.close()

        options = {**options, "relation_context_builder": _relation_context_builder}

        result = client.extract(payload, schema_version="v2", options=options)

        update_task_progress(
            db,
            task_uuid,
            stage="persist",
            progress=55,
            engine_version=result.get("engine_version"),
            log_message=(
                f"extracted nodes={len(result.get('nodes') or [])} "
                f"edges={len(result.get('edges') or [])} "
                f"related_to_ratio={(result.get('meta') or {}).get('related_to_ratio')}"
            ),
        )

        stats = persist_extraction(
            db,
            book_id=task.book_id,
            extract_result=result,
            engine_version=result.get("engine_version"),
            params={"task_id": extract_task_id, **(result.get("meta") or {})},
        )
        db.commit()

        graph_run_id = UUID(stats["graph_run_id"]) if stats.get("graph_run_id") else None
        enrich_stats: dict = {}
        try:
            update_task_progress(
                db,
                task_uuid,
                stage="enrich",
                progress=70,
                log_message="enriching knowledge units",
            )
            enrich_stats = enrich_book_knowledge(
                db,
                book_id=task.book_id,
                graph_run_id=graph_run_id,
            )
            db.commit()
        except Exception as enrich_exc:  # noqa: BLE001
            db.rollback()
            enrich_stats = {"error": str(enrich_exc)[:500]}
            update_task_progress(
                db,
                task_uuid,
                stage="enrich",
                progress=85,
                log_message=f"enrich partial/failed: {enrich_exc}",
                params_patch={"enrich_error": str(enrich_exc)[:500]},
            )

        summarize_stats: dict = {}
        try:
            update_task_progress(
                db,
                task_uuid,
                stage="summarize",
                progress=88,
                log_message="summarizing sections / entity texts / chapters",
            )
            summarize_stats = summarize_book_full(db, book_id=task.book_id)
            db.commit()
        except Exception as summarize_exc:  # noqa: BLE001
            db.rollback()
            summarize_stats = {"error": str(summarize_exc)[:500]}
            update_task_progress(
                db,
                task_uuid,
                stage="summarize",
                progress=92,
                log_message=f"summarize partial/failed: {summarize_exc}",
                params_patch={"summarize_error": str(summarize_exc)[:500]},
            )

        update_task_progress(
            db,
            task_uuid,
            status=TaskStatus.COMPLETED.value,
            stage="done",
            progress=100,
            params_patch={
                "persist_stats": stats,
                "enrich_stats": enrich_stats,
                "summarize_stats": summarize_stats,
            },
            log_message=(
                f"persisted entities={stats.get('entities')} "
                f"relations={stats.get('relations')} evidence={stats.get('evidence')} "
                f"units={enrich_stats.get('units')} deps={enrich_stats.get('learning_dependencies')} "
                f"sections={((summarize_stats.get('sections') or {}).get('sections'))} "
                f"entity_text={((summarize_stats.get('entities') or {}).get('created'))}"
            ),
        )
        # Async embedding index — never blocks extract success
        try:
            from backend.tasks.embeddings import index_embeddings

            index_embeddings.delay(str(task.book_id), True)
        except Exception:
            pass

        # Auto knowledge restructure (TOC rebuild → summaries → book overview)
        auto_restructure = None
        try:
            from backend.services.auto_pipeline import maybe_auto_restructure_after_extract

            auto_restructure = maybe_auto_restructure_after_extract(
                db, task.book_id, force=False, reindex=False
            )
        except Exception:
            pass

        return {
            "ok": True,
            "extract_task_id": extract_task_id,
            "stats": stats,
            "enrich_stats": enrich_stats,
            "summarize_stats": summarize_stats,
            "auto_restructure": auto_restructure,
        }
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        try:
            update_task_progress(
                db,
                task_uuid,
                status=TaskStatus.FAILED.value,
                stage="failed",
                error_message=str(exc)[:4000],
                log_message=f"extract failed: {exc}",
            )
        except Exception:
            pass
        return {"ok": False, "error": str(exc)}
    finally:
        db.close()
