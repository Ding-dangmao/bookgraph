#!/usr/bin/env python3
"""Replace Hello-Agents DB graph with subq entities + subq backfilled relations.

Keeps DeepSeek backfill JSON on disk untouched. Also snapshots prior DB graph.
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

BOOK_ID = UUID("f6eb1896-9a06-43d8-bc14-cfb4edc26765")
OUT = Path("/tmp/subq_extract_compare")
SUBQ_ENTS = OUT / "subq_full_ok.json"
SUBQ_RELS = OUT / "rel_backfill_subq.json"
DS_RELS = OUT / "rel_backfill_deepseek.json"


def snapshot_db_graph() -> dict:
    from backend.core.database import SessionLocal

    db = SessionLocal()
    try:
        ents = db.execute(
            text(
                """
                select e.id::text, e.name, e.canonical_name, e.entity_type, e.description,
                       e.domain, e.aliases, e.has_evidence, e.confidence
                from entities e
                join entity_books eb on eb.entity_id = e.id
                where eb.book_id = :b
                """
            ),
            {"b": str(BOOK_ID)},
        ).mappings().all()
        rels = db.execute(
            text(
                """
                select es.name as source_name, et.name as target_name, r.relation_type,
                       r.description, r.confidence, r.has_evidence
                from relations r
                join graph_runs gr on gr.id = r.extraction_run_id
                join entities es on es.id = r.source_id
                join entities et on et.id = r.target_id
                where gr.book_id = :b
                """
            ),
            {"b": str(BOOK_ID)},
        ).mappings().all()
        return {
            "book_id": str(BOOK_ID),
            "entities": [dict(x) for x in ents],
            "relations": [dict(x) for x in rels],
        }
    finally:
        db.close()


def main() -> int:
    from backend.adapters.docling_graph.client import (
        graph_from_structured,
        unified_document_to_markdown,
    )
    from backend.core.database import SessionLocal
    from backend.core.enums import GraphStatus
    from backend.models.book import Book
    from backend.services.document import build_unified_document
    from backend.services.graph_persist import persist_extraction

    if not SUBQ_ENTS.exists() or not SUBQ_RELS.exists():
        print("missing subq artifacts", flush=True)
        return 2
    if not DS_RELS.exists():
        print("WARNING: deepseek backfill file missing; continuing anyway", flush=True)
    else:
        # Ensure DS artifact is marked kept
        marker = OUT / "KEEP_deepseek_rel_backfill.txt"
        marker.write_text(
            f"DeepSeek relation backfill retained at {DS_RELS}\n"
            f"size={DS_RELS.stat().st_size} bytes\n"
            "Not written to DB; subq graph replaced production instead.\n",
            encoding="utf-8",
        )
        print(f"kept deepseek file: {DS_RELS}", flush=True)

    snap = snapshot_db_graph()
    snap_path = OUT / "previous_db_graph_snapshot.json"
    snap_path.write_text(json.dumps(snap, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(
        f"snapshot previous graph ents={len(snap['entities'])} rels={len(snap['relations'])} -> {snap_path}",
        flush=True,
    )

    ents = (json.loads(SUBQ_ENTS.read_text(encoding="utf-8")).get("graph") or {}).get("entities") or []
    rels = (json.loads(SUBQ_RELS.read_text(encoding="utf-8")).get("relations") or [])
    structured = {
        "title": "Hello-Agents-V1.0.3-20260717",
        "entities": ents,
        "relations": rels,
    }
    print(f"incoming subq ents={len(ents)} rels={len(rels)}", flush=True)

    db = SessionLocal()
    try:
        doc = build_unified_document(db, BOOK_ID)
        md = unified_document_to_markdown(doc.model_dump(mode="json"))
        extract_result = graph_from_structured(
            structured,
            markdown=md,
            schema_version="v2",
            engine_version="subq-backfill-manual",
            meta={
                "provider": "omni",
                "model": "subq/subq-savant-latest",
                "backend": "manual_persist",
                "entities_from": "subq_full_ok.json",
                "relations_from": "rel_backfill_subq.json",
                "deepseek_relations_kept_file": str(DS_RELS),
            },
        )
        stats = persist_extraction(
            db,
            book_id=BOOK_ID,
            extract_result=extract_result,
            engine_version="subq-savant-latest+rel-backfill",
            params={
                "source": "manual_subq_replace",
                "entity_count_in": len(ents),
                "relation_count_in": len(rels),
            },
        )
        book = db.get(Book, BOOK_ID)
        if book is not None:
            book.graph_status = GraphStatus.COMPLETED.value
            db.add(book)
        db.commit()
        print("persist stats", stats, flush=True)

        # verify
        n_e = db.execute(
            text("select count(*) from entity_books where book_id=:b"),
            {"b": str(BOOK_ID)},
        ).scalar()
        n_r = db.execute(
            text(
                """
                select count(*) from relations r
                join graph_runs gr on gr.id=r.extraction_run_id
                where gr.book_id=:b
                """
            ),
            {"b": str(BOOK_ID)},
        ).scalar()
        print(f"verified db entities={n_e} relations={n_r}", flush=True)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
