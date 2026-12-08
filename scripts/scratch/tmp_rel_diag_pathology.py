#!/usr/bin/env python3
"""临时诊断：pathology 关系抽取到底是谁干的、为什么只有 13 条边。

对同一份「229 实体 + 全书 markdown」的关系 prompt，逐个模型直连对比：
  1) 全量 prompt（599KB）→ 看谁被截断/谁吐得少
  2) 分块 prompt（前若干章）→ 验证「分章补边」能不能救
不写 DB。
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from uuid import UUID

import httpx

BOOK_ID = UUID("926b641c-05f7-4076-b163-4331e17804e2")
ALLOWED = {
    "USES", "CALLS_BEFORE", "PART_OF", "BELONGS_TO", "EXPLAINS", "IMPLEMENTS",
    "DEPENDS_ON", "IS_A", "CONTRASTS_WITH", "DERIVED_FROM", "REQUIRES_BEFORE",
}


def _parse(content: str) -> dict:
    t = (content or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    i = t.find("{")
    if i > 0:
        t = t[i:]
    j = t.rfind("}")
    if j >= 0:
        t = t[: j + 1]
    return json.loads(t)


def call(*, base, key, model, messages, max_tokens, timeout=900.0):
    payload = {
        "model": model, "messages": messages, "temperature": 0.1,
        "max_tokens": max_tokens, "stream": False,
    }
    t0 = time.time()
    with httpx.Client(timeout=timeout) as c:
        r = c.post(f"{base.rstrip('/')}/v1/chat/completions",
                   headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                   json=payload)
    el = time.time() - t0
    if r.status_code >= 400:
        return {"ok": False, "model": model, "elapsed": round(el, 1), "error": r.text[:300]}
    data = r.json()
    msg = ((data.get("choices") or [{}])[0].get("message") or {})
    content = (msg.get("content") or "").strip()
    finish = ((data.get("choices") or [{}])[0].get("finish_reason"))
    out = {"ok": True, "model": model, "elapsed": round(el, 1), "finish": finish,
           "usage": data.get("usage"), "chars": len(content)}
    try:
        parsed = _parse(content)
        rels = parsed.get("relations") or []
        out["relations"] = len(rels)
        out["rtype"] = dict(Counter(str(x.get("relation_type") or "").upper() for x in rels if isinstance(x, dict)))
        out["allowed_ratio"] = round(
            sum(1 for x in rels if str(x.get("relation_type") or "").upper() in ALLOWED) / max(1, len(rels)), 2)
    except Exception as exc:  # noqa: BLE001
        out["parse_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        out["head"] = content[:200]
    return out


def main() -> int:
    from backend.adapters.docling_graph.client import unified_document_to_markdown
    from backend.core.config import get_settings
    from backend.core.database import SessionLocal
    from backend.services.document import build_unified_document

    s = get_settings()
    base, key = (s.embedding_base_url or "").rstrip("/"), (s.embedding_api_key or "").strip()
    db = SessionLocal()
    try:
        doc = build_unified_document(db, BOOK_ID)
        md = unified_document_to_markdown(doc.model_dump(mode="json"))
    finally:
        db.close()

    # 复刻 DB 里那 229 个实体（subq 抽的）
    db = SessionLocal()
    try:
        from sqlalchemy import text
        rows = db.execute(text(
            "select e.name, e.entity_type, left(coalesce(e.description,''),160) d "
            "from entities e join entity_books eb on eb.entity_id=e.id where eb.book_id=:b"
        ), {"b": str(BOOK_ID)}).mappings().all()
    finally:
        db.close()
    catalog = [{"name": r["name"], "entity_type": r["entity_type"], "description": r["d"]} for r in rows]
    print(f"markdown_chars={len(md)} entities={len(catalog)}", flush=True)

    system = (
        "You ONLY extract relations among a FIXED entity list. "
        "Do NOT invent new entity names. source_name and target_name MUST exactly match names from the list. "
        "relation_type: USES|CALLS_BEFORE|PART_OF|BELONGS_TO|EXPLAINS|IMPLEMENTS|"
        "DEPENDS_ON|IS_A|CONTRASTS_WITH|DERIVED_FROM|REQUIRES_BEFORE. "
        "Avoid RELATED_TO unless no better type fits. "
        "evidence_quote MUST be a verbatim substring from Source markdown; never invent. "
        "Return ONLY JSON: {\"relations\":[...]} with non-empty relations when possible. "
        "each item: {source_name, target_name, relation_type, description, evidence_quote}."
    )
    user_full = (
        f"Book: pathology\n\nFIXED entities ({len(catalog)}):\n"
        f"{json.dumps(catalog, ensure_ascii=False)}\n\n"
        f"Source markdown:\n```markdown\n{md}\n```\n\nOutput JSON with relations only."
    )
    msgs_full = [{"role": "system", "content": system}, {"role": "user", "content": user_full}]

    results = {}
    print("\n=== A. full-book prompt, what each model actually returns ===", flush=True)
    for model in ["auto/smart", "auto/deepseek", "auto/glm", "subq/subq-savant-latest"]:
        res = call(base=base, key=key, model=model, messages=msgs_full, max_tokens=32768)
        results[model] = res
        print(f"[full] {model}: {json.dumps(res, ensure_ascii=False)[:400]}", flush=True)

    # B. 分章（按 heading 切）→ 验证分块密度
    print("\n=== B. chunked prompt (first chapters) ===", flush=True)
    parts = re.split(r"\n(?=#{1,3} )", md)
    chunk = "\n".join(parts[:40])[:120_000]
    user_chunk = (
        f"Book: pathology (chapter chunk)\n\nFIXED entities ({len(catalog)}):\n"
        f"{json.dumps(catalog, ensure_ascii=False)}\n\n"
        f"Source markdown:\n```markdown\n{chunk}\n```\n\nOutput JSON with relations only."
    )
    msgs_chunk = [{"role": "system", "content": system}, {"role": "user", "content": user_chunk}]
    print(f"chunk_chars={len(chunk)}", flush=True)
    for model in ["auto/smart", "auto/deepseek"]:
        res = call(base=base, key=key, model=model, messages=msgs_chunk, max_tokens=16384)
        results[f"chunk:{model}"] = res
        print(f"[chunk] {model}: {json.dumps(res, ensure_ascii=False)[:400]}", flush=True)

    with open("/tmp/rel_pathology_diag.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print("\nwritten /tmp/rel_pathology_diag.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
