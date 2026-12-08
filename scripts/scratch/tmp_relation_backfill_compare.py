#!/usr/bin/env python3
"""Backfill relations for fixed entity list with deepseek vs subq; compare to DB graph."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path
from uuid import UUID

import httpx

BOOK_ID = UUID("f6eb1896-9a06-43d8-bc14-cfb4edc26765")
BOOK_ID_STR = str(BOOK_ID)
OUT = Path("/tmp/subq_extract_compare")
ENTITIES_SRC = OUT / "subq_full_ok.json"
ALLOWED_REL = {
    "USES",
    "CALLS_BEFORE",
    "PART_OF",
    "BELONGS_TO",
    "EXPLAINS",
    "IMPLEMENTS",
    "DEPENDS_ON",
    "IS_A",
    "CONTRASTS_WITH",
    "DERIVED_FROM",
    "REQUIRES_BEFORE",
}


def _norm(name: str) -> str:
    return " ".join((name or "").strip().lower().split())


def _chat(
    *,
    base: str,
    key: str,
    model: str,
    messages: list[dict],
    temperature: float,
    max_tokens: int,
    timeout: float,
) -> tuple[str, dict]:
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
        "response_format": {"type": "json_object"},
    }
    with httpx.Client(timeout=timeout) as client:
        r = client.post(
            f"{base.rstrip('/')}/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=payload,
        )
    if r.status_code >= 400:
        # retry without response_format / with temp=1 for stubborn models
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:800]}")
    data = r.json()
    msg = ((data.get("choices") or [{}])[0].get("message") or {})
    content = (msg.get("content") or "").strip()
    if not content:
        raise RuntimeError(
            f"empty content finish={((data.get('choices') or [{}])[0].get('finish_reason'))} usage={data.get('usage')}"
        )
    return content, data


def _parse_json(content: str) -> dict:
    text = content.strip()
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


def _filter_relations(raw_rels: list, name_by_norm: dict[str, str]) -> list[dict]:
    out = []
    seen: set[tuple[str, str, str]] = set()
    for r in raw_rels or []:
        if not isinstance(r, dict):
            continue
        s = name_by_norm.get(_norm(str(r.get("source_name") or "")))
        t = name_by_norm.get(_norm(str(r.get("target_name") or "")))
        rtype = str(r.get("relation_type") or "").strip().upper()
        if not s or not t or s == t:
            continue
        if rtype not in ALLOWED_REL:
            continue
        key = (_norm(s), _norm(t), rtype)
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "source_name": s,
                "target_name": t,
                "relation_type": rtype,
                "description": (r.get("description") or "").strip() or None,
                "evidence_quote": (r.get("evidence_quote") or "").strip() or None,
            }
        )
    return out


def run_model(
    *,
    label: str,
    model: str,
    temperature: float,
    entities: list[dict],
    markdown: str,
    base: str,
    key: str,
) -> dict:
    catalog = [
        {
            "name": e.get("name"),
            "entity_type": e.get("entity_type"),
            "description": (e.get("description") or "")[:120],
        }
        for e in entities
    ]
    name_by_norm = {_norm(str(e.get("name") or "")): str(e.get("name")) for e in entities if e.get("name")}
    system = (
        "You ONLY extract relations among a FIXED entity list. "
        "Do NOT invent new entity names. source_name and target_name MUST exactly match names from the list. "
        "Return ONLY JSON: {\"relations\":[...]} where each item has "
        "source_name, target_name, relation_type, description, evidence_quote. "
        f"relation_type must be one of: {', '.join(sorted(ALLOWED_REL))}. "
        "Prefer precise types over RELATED_TO. evidence_quote should be a verbatim substring when possible. "
        "Aim for many high-quality edges covering the whole book; relations array MUST NOT be empty."
    )
    user = (
        f"Book: Hello-Agents-V1.0.3-20260717\n\n"
        f"FIXED entities ({len(catalog)}):\n{json.dumps(catalog, ensure_ascii=False)}\n\n"
        f"Source markdown (for evidence):\n```markdown\n{markdown}\n```\n\n"
        "Output JSON with non-empty relations only."
    )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    print(f"[{label}] model={model} temp={temperature} ents={len(catalog)} md_chars={len(markdown)}", flush=True)
    t0 = time.time()
    try:
        content, raw = _chat(
            base=base,
            key=key,
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=32768,
            timeout=3600.0,
        )
    except RuntimeError as exc:
        # subq sometimes needs temp=1; deepseek may reject response_format — retry plain
        print(f"[{label}] first attempt failed: {exc}; retrying plain json", flush=True)
        payload_msgs = messages
        with httpx.Client(timeout=3600.0) as client:
            r = client.post(
                f"{base.rstrip('/')}/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "messages": payload_msgs,
                    "temperature": 1.0 if "subq" in model else temperature,
                    "max_tokens": 32768,
                    "stream": False,
                },
            )
        if r.status_code >= 400:
            elapsed = round(time.time() - t0, 1)
            return {"ok": False, "label": label, "model": model, "elapsed_sec": elapsed, "error": r.text[:2000]}
        raw = r.json()
        content = (((raw.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        if not content:
            elapsed = round(time.time() - t0, 1)
            return {
                "ok": False,
                "label": label,
                "model": model,
                "elapsed_sec": elapsed,
                "error": f"empty content usage={raw.get('usage')}",
                "usage": raw.get("usage"),
            }

    elapsed = round(time.time() - t0, 1)
    (OUT / f"rel_backfill_{label}_content.txt").write_text(content, encoding="utf-8")
    graph = _parse_json(content)
    rels_raw = graph.get("relations") if isinstance(graph, dict) else None
    if rels_raw is None and isinstance(graph, list):
        rels_raw = graph
    rels = _filter_relations(list(rels_raw or []), name_by_norm)
    dropped = len(list(rels_raw or [])) - len(rels)
    stats = {
        "ok": True,
        "label": label,
        "model": model,
        "elapsed_sec": elapsed,
        "relations_raw": len(list(rels_raw or [])),
        "relations_kept": len(rels),
        "dropped_invalid": dropped,
        "rtype_hist": dict(Counter(r["relation_type"] for r in rels)),
        "with_evidence": sum(1 for r in rels if r.get("evidence_quote")),
        "usage": raw.get("usage") if isinstance(raw, dict) else None,
        "finish": ((raw.get("choices") or [{}])[0].get("finish_reason") if isinstance(raw, dict) else None),
    }
    print(f"[{label}] ok kept={stats['relations_kept']} raw={stats['relations_raw']} dropped={dropped} elapsed={elapsed}s", flush=True)
    out = {"stats": stats, "relations": rels}
    (OUT / f"rel_backfill_{label}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def edge_key(r: dict) -> tuple[str, str, str]:
    return (_norm(r["source_name"]), _norm(r["target_name"]), r["relation_type"])


def load_db_relations() -> list[dict]:
    from sqlalchemy import text
    from backend.core.database import SessionLocal

    db = SessionLocal()
    try:
        rows = db.execute(
            text(
                """
                select es.name as source_name, et.name as target_name, r.relation_type,
                       left(coalesce(r.description,''), 160) as description
                from relations r
                join graph_runs gr on gr.id = r.extraction_run_id
                join entities es on es.id = r.source_id
                join entities et on et.id = r.target_id
                where gr.book_id = :b
                """
            ),
            {"b": BOOK_ID_STR},
        ).mappings().all()
        return [dict(x) for x in rows]
    finally:
        db.close()


def compare(name: str, rels: list[dict], db_rels: list[dict], entity_names: set[str]) -> dict:
    a = {edge_key(r) for r in rels}
    b = {edge_key(r) for r in db_rels}
    # also undirected soft overlap on endpoint pair
    pairs_a = {frozenset((x[0], x[1])) for x in a}
    pairs_b = {frozenset((x[0], x[1])) for x in b}
    # how many endpoints exist in fixed entity list
    endpoints_in_fixed = 0
    for r in db_rels:
        if _norm(r["source_name"]) in {_norm(n) for n in entity_names} and _norm(r["target_name"]) in {
            _norm(n) for n in entity_names
        }:
            endpoints_in_fixed += 1
    return {
        "name": name,
        "n": len(rels),
        "db_n": len(db_rels),
        "exact_overlap": len(a & b),
        "only_new": len(a - b),
        "only_db": len(b - a),
        "pair_overlap": len(pairs_a & pairs_b),
        "db_edges_both_ends_in_fixed_entities": endpoints_in_fixed,
        "rtype_hist": dict(Counter(r["relation_type"] for r in rels)),
        "sample_new": [
            {"source": r["source_name"], "target": r["target_name"], "type": r["relation_type"]}
            for r in rels
            if edge_key(r) not in b
        ][:15],
        "sample_missing_vs_db": [
            {"source": r["source_name"], "target": r["target_name"], "type": r["relation_type"]}
            for r in db_rels
            if edge_key(r) not in a
        ][:15],
    }


def main() -> int:
    from backend.adapters.docling_graph.client import unified_document_to_markdown
    from backend.core.config import get_settings
    from backend.core.database import SessionLocal
    from backend.services.document import build_unified_document

    OUT.mkdir(parents=True, exist_ok=True)
    if not ENTITIES_SRC.exists():
        print(f"missing entities source {ENTITIES_SRC}", flush=True)
        return 2

    full = json.loads(ENTITIES_SRC.read_text(encoding="utf-8"))
    entities = (full.get("graph") or {}).get("entities") or []
    if not entities:
        print("no entities in full extract", flush=True)
        return 2

    settings = get_settings()
    base = (settings.embedding_base_url or "").rstrip("/")
    key = (settings.embedding_api_key or "").strip()

    db = SessionLocal()
    try:
        doc = build_unified_document(db, BOOK_ID)
        md = unified_document_to_markdown(doc.model_dump(mode="json"))
    finally:
        db.close()

    db_rels = load_db_relations()
    print(f"fixed_entities={len(entities)} db_relations={len(db_rels)} md_chars={len(md)}", flush=True)

    # Use full markdown since 4M window works; relations-only should be shorter output.
    cases = [
        ("deepseek", "deepseek/deepseek-v4-flash", 0.1),
        ("subq", "subq/subq-savant-latest", 1.0),
    ]
    results = {}
    for label, model, temp in cases:
        results[label] = run_model(
            label=label,
            model=model,
            temperature=temp,
            entities=entities,
            markdown=md,
            base=base,
            key=key,
        )

    entity_names = {str(e.get("name")) for e in entities if e.get("name")}
    comparisons = {
        "baseline_db": {
            "relations": len(db_rels),
            "rtype_hist": dict(Counter(r["relation_type"] for r in db_rels)),
            "sample": db_rels[:12],
        },
        "fixed_entities_from": "subq_full_ok.json",
        "fixed_entity_count": len(entities),
    }
    for label, res in results.items():
        if not res.get("stats", res).get("ok", res.get("ok", True)) and res.get("ok") is False:
            comparisons[label] = res
            continue
        rels = res.get("relations") or []
        comparisons[label] = {
            "run": res.get("stats") or res,
            "vs_db": compare(label, rels, db_rels, entity_names),
        }

    # cross compare deepseek vs subq if both ok
    if results.get("deepseek", {}).get("relations") is not None and results.get("subq", {}).get("relations") is not None:
        ds = results["deepseek"]["relations"]
        sq = results["subq"]["relations"]
        a = {edge_key(r) for r in ds}
        b = {edge_key(r) for r in sq}
        comparisons["deepseek_vs_subq"] = {
            "exact_overlap": len(a & b),
            "only_deepseek": len(a - b),
            "only_subq": len(b - a),
        }

    (OUT / "rel_backfill_compare.json").write_text(
        json.dumps(comparisons, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(comparisons, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
