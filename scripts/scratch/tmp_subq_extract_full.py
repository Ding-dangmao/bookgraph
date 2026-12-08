#!/usr/bin/env python3
"""Full-book Hello-Agents extract with subq after claimed 4M context bump."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path
from uuid import UUID

import httpx

BOOK_ID = UUID("f6eb1896-9a06-43d8-bc14-cfb4edc26765")
OUT = Path("/tmp/subq_extract_compare")
OUT.mkdir(parents=True, exist_ok=True)
MODEL = "subq/subq-savant-latest"


def main() -> None:
    from backend.adapters.docling_graph.client import unified_document_to_markdown
    from backend.core.config import get_settings
    from backend.core.database import SessionLocal
    from backend.services.document import build_unified_document

    s = get_settings()
    base = s.embedding_base_url.rstrip("/")
    key = s.embedding_api_key.strip()
    db = SessionLocal()
    try:
        doc = build_unified_document(db, BOOK_ID)
        md = unified_document_to_markdown(doc.model_dump(mode="json"))
    finally:
        db.close()

    print(f"full_chars={len(md)} model={MODEL}", flush=True)
    system = (
        "Extract a knowledge graph covering the WHOLE source. "
        "Reply with ONLY a JSON object (no markdown fences) with keys title, entities, relations. "
        "entity_type: Concept|Algorithm|DataStructure|Technology|Theory|Formula|Method|Person. "
        "relation_type: USES|CALLS_BEFORE|PART_OF|BELONGS_TO|EXPLAINS|IMPLEMENTS|DEPENDS_ON|"
        "IS_A|CONTRASTS_WITH|DERIVED_FROM|REQUIRES_BEFORE. "
        "entities: {name, entity_type, description, aliases, domain, evidence_quote}. "
        "relations: {source_name, target_name, relation_type, description, evidence_quote}. "
        "Be thorough across chapters, not only the opening. Keep reasoning short; spend tokens on JSON."
    )
    user = (
        f"Document title: Hello-Agents-V1.0.3-20260717\n\n"
        f"Source markdown:\n```markdown\n{md}\n```\n\nJSON only."
    )
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 1,
        "max_tokens": 65536,
        "stream": False,
    }
    t0 = time.time()
    r = httpx.post(
        f"{base}/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload,
        timeout=3600.0,
    )
    elapsed = round(time.time() - t0, 1)
    print(f"status={r.status_code} elapsed={elapsed}", flush=True)
    (OUT / "raw_full.json").write_text(r.text[:2_000_000], encoding="utf-8")
    if r.status_code >= 400:
        print(r.text[:2000], flush=True)
        (OUT / "full_fail.json").write_text(
            json.dumps(
                {"ok": False, "status": r.status_code, "elapsed": elapsed, "body": r.text[:4000]},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        raise SystemExit(1)

    data = r.json()
    msg = ((data.get("choices") or [{}])[0].get("message") or {})
    content = (msg.get("content") or "").strip()
    print(
        f"finish={data['choices'][0].get('finish_reason')} usage={data.get('usage')} content_len={len(content)}",
        flush=True,
    )
    (OUT / "content_full.txt").write_text(content, encoding="utf-8")
    if not content:
        raise SystemExit("empty content")

    text = content
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    brace = text.find("{")
    if brace > 0:
        text = text[brace:]
    end = text.rfind("}")
    if end >= 0:
        text = text[: end + 1]
    graph = json.loads(text)
    ents = graph.get("entities") or []
    rels = graph.get("relations") or []
    desc = [len((e.get("description") or "")) for e in ents]
    ev = sum(1 for e in ents if (e.get("evidence_quote") or "").strip())
    stats = {
        "ok": True,
        "entities": len(ents),
        "relations": len(rels),
        "avg_desc": int(sum(desc) / len(desc)) if desc else 0,
        "with_ev": ev,
        "elapsed_sec": elapsed,
        "input_chars": len(md),
        "usage": data.get("usage"),
        "etypes": dict(Counter(e.get("entity_type") for e in ents)),
        "rtypes": dict(Counter(r.get("relation_type") for r in rels)),
    }
    print("STATS", stats, flush=True)
    for e in sorted(ents, key=lambda x: -len(x.get("description") or ""))[:12]:
        print(
            "-",
            e.get("name"),
            e.get("entity_type"),
            len(e.get("description") or ""),
            (e.get("description") or "")[:110],
            flush=True,
        )
    (OUT / "subq_full_ok.json").write_text(
        json.dumps({"stats": stats, "graph": graph}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("saved", flush=True)


if __name__ == "__main__":
    main()
