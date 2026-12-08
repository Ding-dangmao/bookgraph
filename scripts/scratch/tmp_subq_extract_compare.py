#!/usr/bin/env python3
"""One-off: extract Hello-Agents graph with subq (no DB persist). Compare richness."""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from uuid import UUID

import httpx

BOOK_ID = UUID("f6eb1896-9a06-43d8-bc14-cfb4edc26765")
MODEL = "subq/subq-savant-latest"
OUT_DIR = Path("/tmp/subq_extract_compare")
SYSTEM = (
    "You extract a knowledge graph from textbook/technical content. "
    "Only use allowed enums. "
    "entity_type: Concept|Algorithm|DataStructure|Technology|Theory|Formula|Method|Person. "
    "relation_type prefer (in order): USES|CALLS_BEFORE|PART_OF|BELONGS_TO|EXPLAINS|"
    "IMPLEMENTS|DEPENDS_ON|IS_A|CONTRASTS_WITH|DERIVED_FROM|REQUIRES_BEFORE. "
    "Avoid RELATED_TO unless no better type fits; if you must use RELATED_TO, keep confidence low. "
    "Include aliases (synonyms / alternate spellings) and optional domain. "
    "evidence_quote must be a verbatim substring of the source when present; never invent quotes. "
    "Prefer entities that have evidence_quote. "
    "Be thorough: cover concepts across the whole provided source, not only the opening. "
    "Respond with ONLY valid JSON object with keys: title, entities, relations. "
    "entities items: {name, entity_type, description, aliases, domain, evidence_quote}. "
    "relations items: {source_name, target_name, relation_type, description, evidence_quote}."
)


def _parse_graph(content: str) -> dict:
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
    return json.loads(text)


def _stats(graph: dict) -> dict:
    ents = graph.get("entities") or []
    rels = graph.get("relations") or []
    desc_lens = [len((e.get("description") or "").strip()) for e in ents]
    ev_n = sum(1 for e in ents if (e.get("evidence_quote") or "").strip())
    etypes: dict[str, int] = {}
    for e in ents:
        t = e.get("entity_type") or "?"
        etypes[t] = etypes.get(t, 0) + 1
    rtypes: dict[str, int] = {}
    for r in rels:
        t = r.get("relation_type") or "?"
        rtypes[t] = rtypes.get(t, 0) + 1
    top = sorted(
        (
            {
                "name": e.get("name"),
                "type": e.get("entity_type"),
                "dlen": len((e.get("description") or "")),
                "d": ((e.get("description") or "")[:120]),
            }
            for e in ents
        ),
        key=lambda x: -x["dlen"],
    )[:12]
    return {
        "entities": len(ents),
        "relations": len(rels),
        "avg_desc_len": int(sum(desc_lens) / len(desc_lens)) if desc_lens else 0,
        "with_evidence": ev_n,
        "entity_types": dict(sorted(etypes.items(), key=lambda kv: -kv[1])),
        "relation_types": dict(sorted(rtypes.items(), key=lambda kv: -kv[1])),
        "top_desc": top,
    }


def _chat(base: str, key: str, messages: list[dict], *, max_tokens: int, timeout: float) -> tuple[str, dict]:
    url = f"{base.rstrip('/')}/v1/chat/completions"
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": 1,  # subq requires temperature=1
        "max_tokens": max_tokens,
        "stream": False,
        "response_format": {"type": "json_object"},
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout) as client:
        r = client.post(url, headers=headers, json=payload)
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:800]}")
    data = r.json()
    msg = ((data.get("choices") or [{}])[0].get("message") or {})
    content = (msg.get("content") or "").strip()
    if not content:
        # some reasoning models may bury JSON oddly
        raise RuntimeError(f"empty content; finish={((data.get('choices') or [{}])[0].get('finish_reason'))} usage={data.get('usage')}")
    return content, data


def run_case(name: str, markdown: str, *, max_tokens: int, timeout: float, base: str, key: str) -> dict:
    user = (
        f"Document title: Hello-Agents-V1.0.3-20260717\n\n"
        f"Source markdown:\n```markdown\n{markdown}\n```\n\n"
        "Extract entities and relations now. Prefer precise relation types over RELATED_TO."
    )
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": user},
    ]
    print(f"[{name}] chars={len(markdown)} max_tokens={max_tokens} timeout={timeout}", flush=True)
    t0 = time.time()
    try:
        content, raw = _chat(base, key, messages, max_tokens=max_tokens, timeout=timeout)
        graph = _parse_graph(content)
        elapsed = round(time.time() - t0, 1)
        stats = _stats(graph)
        out = {
            "ok": True,
            "name": name,
            "model": MODEL,
            "input_chars": len(markdown),
            "elapsed_sec": elapsed,
            "usage": raw.get("usage"),
            "finish_reason": ((raw.get("choices") or [{}])[0].get("finish_reason")),
            "stats": stats,
            "graph": graph,
        }
        print(f"[{name}] ok elapsed={elapsed}s ents={stats['entities']} rels={stats['relations']} avg_d={stats['avg_desc_len']}", flush=True)
        return out
    except Exception as exc:  # noqa: BLE001
        elapsed = round(time.time() - t0, 1)
        print(f"[{name}] FAIL elapsed={elapsed}s: {exc}", flush=True)
        return {
            "ok": False,
            "name": name,
            "model": MODEL,
            "input_chars": len(markdown),
            "elapsed_sec": elapsed,
            "error": str(exc)[:2000],
        }


def main() -> int:
    from backend.adapters.docling_graph.client import unified_document_to_markdown
    from backend.core.config import get_settings
    from backend.core.database import SessionLocal
    from backend.services.document import build_unified_document

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    base = (settings.embedding_base_url or "").rstrip("/")
    key = (settings.embedding_api_key or "").strip()
    if not base or not key:
        print("missing Omni base/key", file=sys.stderr)
        return 2

    db = SessionLocal()
    try:
        doc = build_unified_document(db, BOOK_ID)
        md = unified_document_to_markdown(doc.model_dump(mode="json"))
    finally:
        db.close()

    print(f"full_markdown_chars={len(md)}", flush=True)
    baseline = {
        "name": "current_db_deepseek-v4-flash",
        "entities": 55,
        "relations": 40,
        "avg_desc_len": 24,
        "with_evidence": 55,
        "note": "existing graph_run; extract used markdown[:120000]",
        "input_chars_effective": 120000,
        "lost_chars": max(0, len(md) - 120000),
    }
    (OUT_DIR / "baseline.json").write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    cases = [
        ("subq_120k_same_truncate", md[:120000], 16384, 900.0),
        ("subq_full_book", md, 32768, 3600.0),
    ]
    summary = {"baseline": baseline, "cases": []}
    for name, body, max_tok, timeout in cases:
        result = run_case(name, body, max_tokens=max_tok, timeout=timeout, base=base, key=key)
        slim = {k: v for k, v in result.items() if k != "graph"}
        summary["cases"].append(slim)
        (OUT_DIR / f"{name}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (OUT_DIR / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
