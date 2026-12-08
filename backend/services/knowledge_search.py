"""Knowledge search: name/alias/unit/block match + relation expansion."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import String, cast, or_, select, text
from sqlalchemy.orm import Session

from backend.core.enums import ReviewStatus
from backend.models.chapter import DocumentBlock
from backend.models.graph import (
    Entity,
    EntityBook,
    Evidence,
    KnowledgeUnit,
    LearningDependency,
    Relation,
)
from backend.services.entity_normalize import canonical_name


_STOP = {
    "什么",
    "是",
    "的",
    "和",
    "与",
    "有",
    "什么是",
    "为什么",
    "如何",
    "怎么",
    "怎样",
    "哪个",
    "哪些",
    "是否",
    "存在",
    "区别",
    "关系",
    "调用",
    "先",
    "再",
    "然后",
    "顺序",
    "需要",
    "服务器",
    "函数",
    "之间",
    "一个",
    "这个",
    "那个",
    "吗",
    "呢",
    "了",
    "在",
    "中",
    "对",
    "为",
    "被",
    "把",
    "从",
    "到",
    "及",
    "或",
    "等",
    "请",
    "说明",
    "介绍",
    "解释",
    "有什么区别",
    "有什么关系",
    "调用顺序",
    "的调用顺序是什么",
    "是什么",
}

_QUESTION_SUFFIX_RE = re.compile(
    r"(是什么|有什么区别|有什么关系|的调用顺序是什么|为什么|如何|怎么|吗|呢)+$"
)


@dataclass
class Hit:
    entity_id: UUID
    score: float
    reasons: list[str] = field(default_factory=list)


@dataclass
class SearchResult:
    hits: list[Hit]
    modes: list[str]
    entity_hit_ids: list[UUID]
    unit_hit_entity_ids: list[UUID]
    block_hit_count: int
    seed_ids: list[UUID]
    entity_ids: list[UUID]
    relations: list[Relation]
    learning_deps: list[LearningDependency]
    units_by_entity: dict[UUID, list[KnowledgeUnit]]
    evidence: list[Evidence]
    entities: dict[UUID, Entity]


def _clean_zh_term(term: str) -> str:
    t = _QUESTION_SUFFIX_RE.sub("", term).strip()
    return t


def extract_terms(query: str) -> list[str]:
    """Extract searchable terms from a natural-language question."""
    q = (query or "").strip()
    if not q:
        return []

    terms: list[str] = []
    # Keep parenthesized API names: listen(), accept()
    for m in re.findall(r"[A-Za-z_][A-Za-z0-9_]*\(\)", q):
        terms.append(m)
        terms.append(m.rstrip("()"))

    # Latin tokens (TCP, Socket, HTTP, listen…)
    for m in re.findall(r"[A-Za-z][A-Za-z0-9_./+#\-]{1,}", q):
        if len(m) >= 2:
            terms.append(m)

    # Chinese runs length >= 2 (strip question suffixes)
    for m in re.findall(r"[\u4e00-\u9fff]{2,}", q):
        cleaned = _clean_zh_term(m)
        if cleaned and cleaned not in _STOP and len(cleaned) >= 2:
            terms.append(cleaned)

    # Short exact queries only (e.g. "TCP") — avoid whole sentences as ILIKE terms
    compact = re.sub(r"\s+", "", q)
    if len(compact) <= 24 and not any(
        k in q for k in ("什么", "为什么", "区别", "关系", "顺序", "如何", "怎么")
    ):
        canon = canonical_name(q)
        if canon and len(canon) >= 2:
            terms.append(canon)

    # Dedupe preserve order
    seen: set[str] = set()
    out: list[str] = []
    for t in terms:
        key = t.lower()
        if key in seen or key in _STOP:
            continue
        if len(t) < 2:
            continue
        # Drop pure question fragments
        if t in {"有什么", "是什么", "为什么"}:
            continue
        seen.add(key)
        out.append(t)
    return out[:16]


def content_search_terms(terms: list[str]) -> list[str]:
    """Stronger terms for unit/block ILIKE — avoid generic Chinese fragments."""
    out: list[str] = []
    for t in terms:
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_./+#\-()]{1,}", t):
            out.append(t)
        elif re.fullmatch(r"[\u4e00-\u9fff]{2,12}", t) and t not in _STOP:
            out.append(t)
    return out[:8]


def infer_focus(query: str) -> str:
    q = query or ""
    if any(k in q for k in ("区别", "对比", "不同", "vs", "VS", "和什么不同")):
        return "comparison"
    if any(k in q for k in ("为什么", "原理", "原因")):
        return "principle"
    if any(k in q for k in ("顺序", "流程", "先", "再调用", "步骤")):
        return "flow"
    if any(k in q for k in ("是否存在", "有没有", "包含", "出现过")):
        return "existence"
    if any(k in q for k in ("什么是", "是什么", "定义", "介绍")):
        return "definition"
    return "general"


def _book_entity_ids(db: Session, book_ids: list[UUID] | None) -> set[UUID] | None:
    if not book_ids:
        return None
    ids = list(
        db.scalars(select(EntityBook.entity_id).where(EntityBook.book_id.in_(book_ids))).all()
    )
    return set(ids)


def _add_hit(bucket: dict[UUID, Hit], entity_id: UUID, score: float, reason: str) -> None:
    hit = bucket.get(entity_id)
    if hit is None:
        bucket[entity_id] = Hit(entity_id=entity_id, score=score, reasons=[reason])
        return
    hit.score += score
    if reason not in hit.reasons:
        hit.reasons.append(reason)


def search_entities_by_name(
    db: Session,
    terms: list[str],
    *,
    scope: set[UUID] | None,
) -> dict[UUID, Hit]:
    hits: dict[UUID, Hit] = {}
    if not terms:
        return hits

    for term in terms:
        t = term.strip()
        if not t:
            continue
        pattern = f"%{t}%"
        canon = canonical_name(t) or t.lower()

        stmt = select(Entity).where(
            or_(
                Entity.name.ilike(pattern),
                Entity.canonical_name.ilike(pattern),
                Entity.canonical_name == canon,
                cast(Entity.aliases, String).ilike(pattern),
            )
        )
        if scope is not None:
            if not scope:
                return hits
            stmt = stmt.where(Entity.id.in_(scope))
        stmt = stmt.limit(80)
        rows = list(db.scalars(stmt).all())
        for e in rows:
            score = 0.0
            reasons: list[str] = []
            name_l = (e.name or "").lower()
            canon_e = (e.canonical_name or "").lower()
            term_l = t.lower()
            if name_l == term_l or canon_e == canon:
                score += 10.0
                reasons.append("exact_name")
            elif term_l in name_l or term_l in canon_e:
                score += 6.0
                reasons.append("name_contains")
            aliases = [str(a).lower() for a in (e.aliases or [])]
            if any(term_l == a or term_l in a for a in aliases):
                score += 7.0
                reasons.append("alias_match")
            if not reasons:
                score += 3.0
                reasons.append("name_fuzzy")
            for r in reasons:
                _add_hit(hits, e.id, score / len(reasons), r)
    return hits


def search_units(
    db: Session,
    terms: list[str],
    *,
    scope: set[UUID] | None,
) -> dict[UUID, Hit]:
    hits: dict[UUID, Hit] = {}
    if not terms:
        return hits
    for term in terms:
        pattern = f"%{term}%"
        stmt = select(KnowledgeUnit).where(
            or_(
                KnowledgeUnit.content.ilike(pattern),
                KnowledgeUnit.title.ilike(pattern),
            )
        )
        if scope is not None:
            if not scope:
                return hits
            stmt = stmt.where(KnowledgeUnit.entity_id.in_(scope))
        stmt = stmt.limit(60)
        for u in db.scalars(stmt).all():
            _add_hit(hits, u.entity_id, 4.0, "unit_keyword")
    return hits


def search_blocks(
    db: Session,
    terms: list[str],
    *,
    book_ids: list[UUID] | None,
) -> tuple[dict[UUID, Hit], int]:
    """Match document_blocks via FTS (content_tsv) with ILIKE fallback."""
    hits: dict[UUID, Hit] = {}
    if not terms:
        return hits, 0

    block_ids: set[UUID] = set()
    query = " ".join(terms[:6]).strip()
    if query:
        sql = """
            SELECT id FROM document_blocks
            WHERE content_tsv @@ plainto_tsquery('simple', :q)
        """
        params: dict[str, Any] = {"q": query}
        if book_ids:
            sql += " AND book_id = ANY(:book_ids)"
            params["book_ids"] = [str(b) for b in book_ids]
        sql += " LIMIT 80"
        try:
            rows = db.execute(text(sql), params).fetchall()
            block_ids.update(UUID(str(r[0])) for r in rows)
        except Exception:
            # content_tsv may be missing before migration; fall through to ILIKE
            pass

    if len(block_ids) < 10:
        for term in terms[:6]:
            pattern = f"%{term}%"
            stmt = select(DocumentBlock.id).where(DocumentBlock.content.ilike(pattern))
            if book_ids:
                stmt = stmt.where(DocumentBlock.book_id.in_(book_ids))
            stmt = stmt.limit(40)
            block_ids.update(db.scalars(stmt).all())

    if not block_ids:
        return hits, 0

    ev_rows = list(
        db.scalars(
            select(Evidence).where(
                Evidence.block_id.in_(block_ids),
                Evidence.entity_id.is_not(None),
            )
        ).all()
    )
    for ev in ev_rows:
        if ev.entity_id:
            _add_hit(hits, ev.entity_id, 3.5, "block_evidence")
    return hits, len(block_ids)


def expand_relations(
    db: Session,
    seed_ids: list[UUID],
    *,
    max_hops: int = 2,
    max_nodes: int = 40,
) -> tuple[list[UUID], list[Relation], list[LearningDependency]]:
    if not seed_ids:
        return [], [], []

    kept: set[UUID] = set(seed_ids)
    frontier = set(seed_ids)
    all_rels: list[Relation] = []
    seen_rel: set[UUID] = set()

    for _ in range(max(0, max_hops)):
        if len(kept) >= max_nodes or not frontier:
            break
        rels = list(
            db.scalars(
                select(Relation).where(
                    or_(
                        Relation.source_id.in_(frontier),
                        Relation.target_id.in_(frontier),
                    ),
                    Relation.review_status != ReviewStatus.REJECTED.value,
                )
            ).all()
        )
        next_frontier: set[UUID] = set()
        for r in rels:
            if r.id in seen_rel:
                continue
            seen_rel.add(r.id)
            all_rels.append(r)
            for nid in (r.source_id, r.target_id):
                if nid not in kept and len(kept) < max_nodes:
                    kept.add(nid)
                    next_frontier.add(nid)
        frontier = next_frontier

    # Verified learning deps only — as formal prerequisite edges (not mixed into relations)
    deps = list(
        db.scalars(
            select(LearningDependency).where(
                or_(
                    LearningDependency.source_entity_id.in_(kept),
                    LearningDependency.target_entity_id.in_(kept),
                ),
                LearningDependency.review_status == ReviewStatus.VERIFIED.value,
            )
        ).all()
    )
    for d in deps:
        if len(kept) >= max_nodes:
            break
        kept.add(d.source_entity_id)
        kept.add(d.target_entity_id)

    # Filter relations to kept nodes
    edges = [
        r
        for r in all_rels
        if r.source_id in kept and r.target_id in kept
    ]
    return list(kept), edges, deps


def load_units_and_evidence(
    db: Session,
    entity_ids: list[UUID],
    *,
    include_evidence: bool,
    book_ids: list[UUID] | None,
) -> tuple[dict[UUID, list[KnowledgeUnit]], list[Evidence]]:
    units_by: dict[UUID, list[KnowledgeUnit]] = {eid: [] for eid in entity_ids}
    if entity_ids:
        units = list(
            db.scalars(
                select(KnowledgeUnit)
                .where(
                    KnowledgeUnit.entity_id.in_(entity_ids),
                    KnowledgeUnit.review_status != ReviewStatus.REJECTED.value,
                )
                .order_by(KnowledgeUnit.unit_type.asc())
            ).all()
        )
        for u in units:
            units_by.setdefault(u.entity_id, []).append(u)

    evidence: list[Evidence] = []
    if include_evidence and entity_ids:
        stmt = select(Evidence).where(Evidence.entity_id.in_(entity_ids))
        if book_ids:
            stmt = stmt.where(Evidence.book_id.in_(book_ids))
        evidence = list(db.scalars(stmt.limit(120)).all())
    return units_by, evidence


def rrf_fuse(ranked_lists: list[list[UUID]], *, k: int = 60) -> dict[UUID, float]:
    scores: dict[UUID, float] = {}
    for lst in ranked_lists:
        for rank, eid in enumerate(lst, start=1):
            if eid is None:
                continue
            scores[eid] = scores.get(eid, 0.0) + 1.0 / (k + rank)
    return scores


def search_tsvector(
    db: Session,
    query: str,
    *,
    book_ids: list[UUID] | None,
    limit: int = 40,
) -> list[UUID]:
    """Full-text over embedding_chunks.content_tsv → entity ids."""
    q = (query or "").strip()
    if not q:
        return []
    try:
        sql = """
            SELECT DISTINCT COALESCE(entity_id, CASE WHEN source_type='entity' THEN source_id END) AS eid
            FROM embedding_chunks
            WHERE content_tsv @@ plainto_tsquery('simple', :q)
        """
        params: dict = {"q": q, "lim": limit}
        if book_ids:
            sql += " AND book_id = ANY(:books)"
            params["books"] = [str(b) for b in book_ids]
        sql += " AND COALESCE(entity_id, CASE WHEN source_type='entity' THEN source_id END) IS NOT NULL"
        sql += " LIMIT :lim"
        rows = db.execute(text(sql), params).fetchall()
        out: list[UUID] = []
        for r in rows:
            if r[0]:
                out.append(UUID(str(r[0])))
        return out
    except Exception:
        db.rollback()
        return []


def search_vector(
    db: Session,
    query: str,
    *,
    book_ids: list[UUID] | None,
    top_k: int = 40,
) -> tuple[list[UUID], str | None]:
    """Dense retrieval via BGE embeddings stored in pgvector.

    Returns (entity_ids_ranked, mode_or_error_tag).
    """
    from backend.core.config import get_settings
    from backend.services.embedding_client import EmbeddingError, embed_query, embedding_health

    settings = get_settings()
    if not settings.hybrid_search_enabled:
        return [], None
    if not embedding_health():
        return [], "vector_unavailable"
    try:
        vec = embed_query(query)
    except EmbeddingError:
        return [], "vector_unavailable"

    vec_lit = "[" + ",".join(str(float(x)) for x in vec) + "]"
    max_dist = float(settings.vector_max_distance)
    try:
        sql = """
            SELECT COALESCE(entity_id, CASE WHEN source_type='entity' THEN source_id END) AS eid,
                   embedding <=> CAST(:qvec AS vector) AS dist
            FROM embedding_chunks
            WHERE COALESCE(entity_id, CASE WHEN source_type='entity' THEN source_id END) IS NOT NULL
              AND (embedding <=> CAST(:qvec AS vector)) <= :max_dist
        """
        params: dict = {"qvec": vec_lit, "lim": top_k, "max_dist": max_dist}
        if book_ids:
            sql += " AND book_id = ANY(:books)"
            params["books"] = [str(b) for b in book_ids]
        sql += " ORDER BY dist ASC LIMIT :lim"
        rows = db.execute(text(sql), params).fetchall()
        ranked: list[UUID] = []
        seen: set[UUID] = set()
        for r in rows:
            eid = UUID(str(r[0]))
            if eid in seen:
                continue
            seen.add(eid)
            ranked.append(eid)
        return ranked, "vector_bge" if ranked else None
    except Exception:
        db.rollback()
        return [], "vector_unavailable"


def search_knowledge(
    db: Session,
    query: str,
    *,
    book_ids: list[UUID] | None = None,
    expand: bool = True,
    max_hops: int = 2,
    max_nodes: int = 40,
    include_evidence: bool = True,
) -> SearchResult:
    from backend.core.config import get_settings

    settings = get_settings()
    terms = extract_terms(query)
    scope = _book_entity_ids(db, book_ids)
    modes: list[str] = []
    merged: dict[UUID, Hit] = {}

    name_hits = search_entities_by_name(db, terms, scope=scope)
    if name_hits:
        modes.append("entity_name_alias")
        for eid, hit in name_hits.items():
            _add_hit(merged, eid, hit.score, ",".join(hit.reasons))

    content_terms = content_search_terms(terms)
    unit_hits = search_units(db, content_terms, scope=scope)
    if unit_hits:
        modes.append("knowledge_unit")
        for eid, hit in unit_hits.items():
            _add_hit(merged, eid, hit.score, "unit_keyword")

    block_hits, block_count = search_blocks(db, content_terms, book_ids=book_ids)
    if block_hits:
        modes.append("document_block")
        for eid, hit in block_hits.items():
            if scope is not None and eid not in scope:
                continue
            _add_hit(merged, eid, hit.score, "block_evidence")

    # --- Hybrid: Infinity (primary) or PG tsvector + dense + RRF (fallback) ---
    tsv_ranked: list[UUID] = []
    vec_ranked: list[UUID] = []
    infinity_ranked: list[UUID] = []
    used_infinity = False

    if settings.infinity_enabled:
        from backend.services.infinity_index import search_infinity_hybrid

        infinity_ranked, inf_mode = search_infinity_hybrid(
            query, book_ids=book_ids, top_k=settings.infinity_top_k or settings.vector_top_k
        )
        if inf_mode == "infinity_unavailable":
            modes.append("infinity_unavailable")
        elif inf_mode == "infinity_hybrid":
            used_infinity = True
            modes.append("infinity_hybrid")
            for i, eid in enumerate(infinity_ranked):
                if scope is not None and eid not in scope:
                    continue
                _add_hit(merged, eid, 6.0 - min(i, 20) * 0.05, "infinity_hybrid")

    if not used_infinity:
        tsv_ranked = search_tsvector(
            db, query, book_ids=book_ids, limit=settings.vector_top_k
        )
        if tsv_ranked:
            modes.append("tsvector")
            for i, eid in enumerate(tsv_ranked):
                if scope is not None and eid not in scope:
                    continue
                _add_hit(merged, eid, 5.0 - min(i, 20) * 0.05, "tsvector")

        vec_ranked, vec_mode = search_vector(
            db, query, book_ids=book_ids, top_k=settings.vector_top_k
        )
        if vec_mode == "vector_unavailable":
            modes.append("vector_unavailable")
        elif vec_ranked:
            modes.append(vec_mode or "vector_bge")
            for i, eid in enumerate(vec_ranked):
                if scope is not None and eid not in scope:
                    continue
                _add_hit(merged, eid, 5.5 - min(i, 20) * 0.05, "vector_bge")

        lexical_ranked = [
            h.entity_id
            for h in sorted(merged.values(), key=lambda h: (-h.score, str(h.entity_id)))
        ]
        rrf_lists: list[list[UUID]] = []
        if lexical_ranked:
            rrf_lists.append(lexical_ranked)
        if tsv_ranked:
            rrf_lists.append(tsv_ranked)
        if vec_ranked:
            rrf_lists.append(vec_ranked)

        if len(rrf_lists) >= 2:
            modes.append("rrf")
            rrf_scores = rrf_fuse(rrf_lists, k=settings.rrf_k)
            for eid, sc in rrf_scores.items():
                _add_hit(merged, eid, sc * 20.0, "rrf")

    ranked = sorted(merged.values(), key=lambda h: (-h.score, str(h.entity_id)))
    # Prefer name/alias hits as seeds; content-only hits fill remaining slots
    name_seeds = [
        h.entity_id
        for h in ranked
        if any(
            r in {"exact_name", "name_contains", "alias_match", "name_fuzzy"}
            for reason in h.reasons
            for r in reason.split(",")
        )
    ]
    other_seeds = [h.entity_id for h in ranked if h.entity_id not in set(name_seeds)]
    seed_ids = (name_seeds + other_seeds)[:12]

    entity_ids = list(seed_ids)
    relations: list[Relation] = []
    deps: list[LearningDependency] = []
    if expand and seed_ids:
        modes.append("relation_expand")
        entity_ids, relations, deps = expand_relations(
            db, seed_ids, max_hops=max_hops, max_nodes=max_nodes
        )

    entities: dict[UUID, Entity] = {}
    load_ids = list({*entity_ids, *seed_ids})
    if load_ids:
        entities = {
            e.id: e for e in db.scalars(select(Entity).where(Entity.id.in_(load_ids))).all()
        }

    units_by, evidence = load_units_and_evidence(
        db,
        list(entities.keys()),
        include_evidence=include_evidence,
        book_ids=book_ids,
    )

    return SearchResult(
        hits=ranked,
        modes=modes,
        entity_hit_ids=[
            h.entity_id
            for h in ranked
            if "exact_name" in ",".join(h.reasons)
            or "name_contains" in ",".join(h.reasons)
            or "alias_match" in ",".join(h.reasons)
        ],
        unit_hit_entity_ids=list(unit_hits.keys()),
        block_hit_count=block_count,
        seed_ids=seed_ids,
        entity_ids=list(entities.keys()),
        relations=relations,
        learning_deps=deps,
        units_by_entity=units_by,
        evidence=evidence,
        entities=entities,
    )


__all__ = [
    "Hit",
    "SearchResult",
    "extract_terms",
    "infer_focus",
    "search_knowledge",
    "rrf_fuse",
    "search_tsvector",
    "search_vector",
]
