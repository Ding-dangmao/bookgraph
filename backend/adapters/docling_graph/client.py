"""Knowledge-graph adapter: UnifiedDocument → nodes/edges/provenance.

Uses LiteLLM remote inference with a Docling-Graph-style constrained Pydantic
template (DeepSeek by default). Full `docling-graph` package is not bundled
because it pulls torch/CUDA; the Adapter contract and schema discipline are kept.
"""

from __future__ import annotations

import json
import logging
import os
import re
from abc import ABC, abstractmethod
from typing import Any
from uuid import uuid4

from backend.core.config import get_settings
from backend.services.entity_normalize import (
    build_key_remap,
    canonical_name as normalize_canonical,
    normalize_display_name,
    normalize_extraction_nodes,
    remap_edge_keys,
)

logger = logging.getLogger(__name__)


class DoclingGraphError(RuntimeError):
    pass


class DoclingGraphClient(ABC):
    """Extract entities/relations from a unified document representation."""

    @abstractmethod
    def extract(
        self,
        unified_document: dict[str, Any],
        *,
        schema_version: str = "v1",
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return graph result with nodes, edges, and provenance."""

    @abstractmethod
    def health(self) -> bool:
        """Return True if extraction backend is configured and reachable."""


_BLOCK_ANCHOR_RE = re.compile(r"<!--\s*block:([0-9a-fA-F-]{36})\s*-->")


def unified_document_to_markdown(unified_document: dict[str, Any]) -> str:
    """Serialize UnifiedDocument chapters/blocks into markdown with block anchors.

    Each block id is emitted at most once (multi-hang chapters used to duplicate
    text and blow up prompt size / break quote alignment).
    """
    lines: list[str] = []
    title = unified_document.get("title") or "Untitled"
    lines.append(f"# {title}")
    lines.append("")
    seen_block_ids: set[str] = set()

    def walk_chapters(chapters: list[dict[str, Any]], depth: int = 1) -> None:
        for ch in chapters or []:
            heading = "#" * min(depth + 1, 6)
            lines.append(f"{heading} {ch.get('title') or 'Untitled chapter'}")
            lines.append("")
            for block in ch.get("blocks") or []:
                block_id = str(block.get("id") or "").strip()
                if block_id and block_id in seen_block_ids:
                    continue
                if block_id:
                    seen_block_ids.add(block_id)
                    lines.append(f"<!-- block:{block_id} -->")
                content = (block.get("content") or "").strip()
                btype = block.get("block_type") or "paragraph"
                if not content and btype != "image":
                    continue
                if btype == "heading":
                    lines.append(f"### {content}")
                elif btype in {"code", "formula", "table"}:
                    lines.append("```")
                    lines.append(content)
                    lines.append("```")
                elif btype == "image":
                    lines.append(f"[image] {content or '(no caption)'}")
                else:
                    lines.append(content)
                page = block.get("page_number")
                if page is not None:
                    lines.append(f"*(page {page})*")
                lines.append("")
            walk_chapters(ch.get("children") or [], depth + 1)

    walk_chapters(unified_document.get("chapters") or [])
    return "\n".join(lines).strip() + "\n"


def _resolve_relation_context(
    options: dict[str, Any], entities: list[dict[str, Any]]
) -> str | None:
    """Return relation context text from options (string or builder callable).

    The pipeline passes either pre-built text (relations-only path, entities are
    already known) or a builder callable (two-phase path, entities only exist
    after phase 1). Without context we fall back to the full markdown prompt.
    """
    ctx: Any = options.get("relation_context")
    if callable(ctx):
        try:
            ctx = ctx(entities)
        except Exception as exc:  # noqa: BLE001
            logger.warning("relation context callable failed: %s", exc)
            ctx = None
    if not ctx:
        builder = options.get("relation_context_builder")
        if callable(builder):
            try:
                ctx = builder(entities)
            except Exception as exc:  # noqa: BLE001
                logger.warning("relation context builder failed: %s", exc)
                ctx = None
    text = str(ctx or "").strip()
    return text or None


def _canonical_name(name: str) -> str:
    return normalize_canonical(name) or " ".join((name or "").strip().lower().split())


def _normalize_for_match(text: str) -> str:
    """Collapse whitespace / fancy quotes for resilient quote alignment."""
    t = (text or "").replace("\u201c", '"').replace("\u201d", '"')
    t = t.replace("\u2018", "'").replace("\u2019", "'")
    t = t.replace("：", ":").replace("，", ",").replace("。", ".")
    return re.sub(r"\s+", "", t)


def _find_block_id_for_quote(markdown: str, quote: str | None) -> str | None:
    if not quote:
        return None
    q = quote.strip()
    if not q:
        return None

    def _locate(raw: str) -> int:
        idx = markdown.find(raw)
        if idx >= 0:
            return idx
        # whitespace-insensitive search on a compact map is expensive; try prefixes.
        for n in (120, 80, 60, 40, 24):
            pref = raw[:n]
            if len(pref) < 12:
                break
            idx = markdown.find(pref)
            if idx >= 0:
                return idx
        compact_md = _normalize_for_match(markdown)
        compact_q = _normalize_for_match(raw)
        if len(compact_q) >= 12:
            cidx = compact_md.find(compact_q[:80] if len(compact_q) > 80 else compact_q)
            if cidx >= 0:
                # Approximate: walk markdown accumulating non-space until cidx.
                seen = 0
                for i, ch in enumerate(markdown):
                    if not ch.isspace():
                        if seen == cidx:
                            return i
                        seen += 1
        return -1

    idx = _locate(q)
    if idx < 0:
        return None
    matches = list(_BLOCK_ANCHOR_RE.finditer(markdown[: idx + 1]))
    if not matches:
        return None
    return matches[-1].group(1)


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


def graph_from_structured(
    structured: dict[str, Any],
    *,
    markdown: str,
    schema_version: str,
    engine_version: str | None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    provenance: list[dict[str, Any]] = []
    key_by_name: dict[str, str] = {}

    raw_nodes: list[dict[str, Any]] = []
    for ent in structured.get("entities") or []:
        name = normalize_display_name(str(ent.get("name") or ""))
        if not name:
            continue
        entity_type = ent.get("entity_type") or "Concept"
        canon = _canonical_name(name)
        key = f"{canon}::{entity_type}"
        key_by_name[canon] = key
        for alias in ent.get("aliases") or []:
            ac = _canonical_name(str(alias))
            if ac:
                key_by_name[ac] = key
        node = {
            "id": str(uuid4()),
            "key": key,
            "name": name,
            "canonical_name": canon,
            "entity_type": entity_type,
            "description": ent.get("description"),
            "aliases": list(ent.get("aliases") or []),
            "domain": ent.get("domain"),
            "confidence": 0.9 if (ent.get("evidence_quote") or "").strip() else 0.45,
            "raw": ent,
        }
        raw_nodes.append(node)
        quote = (ent.get("evidence_quote") or "").strip() or None
        if quote:
            provenance.append(
                {
                    "node_key": key,
                    "quote": quote,
                    "page_number": None,
                    "block_id": _find_block_id_for_quote(markdown, quote),
                    "bbox": None,
                    "coord_system": None,
                    "raw": {"from": "entity.evidence_quote"},
                }
            )

    nodes = normalize_extraction_nodes(raw_nodes)
    key_remap = build_key_remap(raw_nodes, nodes)
    # refresh name→key after merge
    key_by_name = {}
    for n in nodes:
        key_by_name[str(n.get("canonical_name"))] = n["key"]
        for alias in n.get("aliases") or []:
            ac = _canonical_name(str(alias))
            if ac:
                key_by_name[ac] = n["key"]

    for rel in structured.get("relations") or []:
        src_name = _canonical_name(str(rel.get("source_name") or ""))
        tgt_name = _canonical_name(str(rel.get("target_name") or ""))
        src_key = key_by_name.get(src_name)
        tgt_key = key_by_name.get(tgt_name)
        if not src_key or not tgt_key or src_key == tgt_key:
            continue
        relation_type = str(rel.get("relation_type") or "RELATED_TO").upper()
        has_quote = bool((rel.get("evidence_quote") or "").strip())
        conf = 0.9 if has_quote else 0.4
        if relation_type == "RELATED_TO":
            conf = min(conf, 0.35)
        edges.append(
            {
                "source_key": src_key,
                "target_key": tgt_key,
                "relation_type": relation_type,
                "description": rel.get("description"),
                "confidence": conf,
            }
        )
        quote = (rel.get("evidence_quote") or "").strip() or None
        if quote:
            provenance.append(
                {
                    "source_key": src_key,
                    "target_key": tgt_key,
                    "relation_type": relation_type,
                    "quote": quote,
                    "page_number": None,
                    "block_id": _find_block_id_for_quote(markdown, quote),
                    "bbox": None,
                    "coord_system": None,
                    "raw": {"from": "relation.evidence_quote"},
                }
            )

    edges = remap_edge_keys(edges, key_remap)
    # remap provenance node/edge keys
    for prov in provenance:
        if prov.get("node_key") in key_remap:
            prov["node_key"] = key_remap[prov["node_key"]]
        if prov.get("source_key") in key_remap:
            prov["source_key"] = key_remap[prov["source_key"]]
        if prov.get("target_key") in key_remap:
            prov["target_key"] = key_remap[prov["target_key"]]

    related = sum(1 for e in edges if e.get("relation_type") == "RELATED_TO")
    return {
        "schema_version": schema_version if schema_version.startswith("v") else "v2",
        "engine": "litellm+bookgraph-template",
        "engine_version": engine_version,
        "nodes": nodes,
        "edges": edges,
        "provenance": provenance,
        "meta": {
            **(meta or {}),
            "related_to_count": related,
            "related_to_ratio": (related / len(edges)) if edges else 0.0,
            "node_count": len(nodes),
            "edge_count": len(edges),
        },
    }


class LocalDoclingGraphClient(DoclingGraphClient):
    """LiteLLM remote client with constrained BookKnowledgeGraph schema."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def _ensure_env(self) -> None:
        provider = (self.settings.docling_graph_provider or "deepseek").strip().lower()
        model = (self.settings.docling_graph_model or "deepseek-v4-flash").strip()
        if provider == "deepseek":
            key = self.settings.deepseek_api_key or self.settings.openai_api_key
            if key:
                os.environ["DEEPSEEK_API_KEY"] = key
        elif self.settings.openai_api_key:
            os.environ.setdefault("OPENAI_API_KEY", self.settings.openai_api_key)
        self._provider = provider
        self._model = model

    def health(self) -> bool:
        from backend.services.model_router import ensure_llm_ready_for_slot

        if ensure_llm_ready_for_slot("graph_entities"):
            return True
        if ensure_llm_ready_for_slot("graph_relations"):
            return True
        self._ensure_env()
        if self._provider == "deepseek":
            return bool(self.settings.deepseek_api_key or os.environ.get("DEEPSEEK_API_KEY"))
        return bool(self.settings.openai_api_key or os.environ.get("OPENAI_API_KEY"))

    @staticmethod
    def _parse_json_obj(content: str) -> dict[str, Any]:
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

    def _chat_json(
        self,
        slot: str,
        messages: list[dict[str, Any]],
        *,
        temperature: float,
        max_tokens: int,
        timeout: float,
    ) -> tuple[dict[str, Any], str]:
        from backend.services.model_router import ModelRouteExhausted, chat_with_failover

        try:
            content, model = chat_with_failover(
                slot,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format={"type": "json_object"},
                timeout=timeout,
            )
            return self._parse_json_obj(content or "{}"), model
        except Exception:
            content, model = chat_with_failover(
                slot,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
            return self._parse_json_obj(content or "{}"), model

    def _chat_json_relations(
        self,
        slot: str,
        messages: list[dict[str, Any]],
        *,
        temperature: float,
        max_tokens: int,
        timeout: float,
        min_relations: int,
    ) -> tuple[dict[str, Any], str]:
        """Relation call with a quality floor: too-few edges ⇒ try the next model.

        Plain RR failover accepts a near-empty relation set as success (a weak
        model once returned 13 edges for 229 entities). Here each attempt is
        counted, under-producing models are skipped, and the best result is kept.
        """
        from backend.services.model_router import (
            ModelRouteExhausted,
            build_attempt_order,
            chat_one_model,
        )

        errors: list[str] = []
        best: tuple[int, dict[str, Any], str] | None = None
        for model in build_attempt_order(slot):
            content: str | None = None
            for use_format in (True, False):
                try:
                    content = chat_one_model(
                        model,
                        messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        response_format={"type": "json_object"} if use_format else None,
                        timeout=timeout,
                    )
                    break
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "slot=%s relation call failed model=%s format=%s: %s",
                        slot, model, use_format, str(exc)[:200],
                    )
            if content is None:
                errors.append(f"{model}: call_failed")
                continue
            try:
                parsed = self._parse_json_obj(content or "{}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{model}: bad_json({str(exc)[:80]})")
                logger.warning("slot=%s relation non-JSON model=%s: %s", slot, model, str(exc)[:200])
                continue
            rels = parsed.get("relations") if isinstance(parsed, dict) else None
            n = len(rels or [])
            if best is None or n > best[0]:
                best = (n, parsed, model)
            if n >= min_relations:
                if errors:
                    logger.info(
                        "slot=%s relations recovered model=%s n=%s after %s fails",
                        slot, model, n, len(errors),
                    )
                return parsed, model
            errors.append(f"{model}: too_few({n})")
            logger.warning(
                "slot=%s relation attempt too few model=%s n=%s min=%s",
                slot, model, n, min_relations,
            )
        if best is not None:
            logger.warning(
                "slot=%s relations below floor for all models; best n=%s model=%s min=%s",
                slot, best[0], best[2], min_relations,
            )
            return best[1], best[2]
        raise ModelRouteExhausted(slot, errors)

    def extract(
        self,
        unified_document: dict[str, Any],
        *,
        schema_version: str = "v2",
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Two-phase extract: entities (graph_entities) then relations (graph_relations)."""
        from backend.services.model_router import (
            ModelRouteExhausted,
            ensure_llm_ready_for_slot,
        )

        if not self.health():
            raise DoclingGraphError(
                "Docling-Graph LLM is not configured (set OmniRoute / DEEPSEEK_API_KEY)"
            )
        self._ensure_env()
        options = options or {}
        schema_version = schema_version or "v2"
        timeout = float(options.get("timeout") or 3600.0)

        markdown = unified_document_to_markdown(unified_document)
        if len(markdown.strip()) < 20:
            raise DoclingGraphError("unified document has insufficient text for extraction")

        from backend.adapters.docling_graph.templates import (
            BookEntitiesOnly,
            BookKnowledgeGraph,
            BookRelationsOnly,
        )

        if not ensure_llm_ready_for_slot("graph_entities"):
            raise DoclingGraphError("graph_entities slot has no usable LLM credentials")

        # ---- Phase 1: entities (default Subq, long context) ----
        # No input char cap (legacy 120k removed). Subq 4M window + quota is enough;
        # only options["entity_markdown_max_chars"] can optionally re-enable a limit.
        entity_md_limit = options.get("entity_markdown_max_chars")
        if entity_md_limit is None:
            entity_markdown = markdown
        else:
            entity_markdown = markdown[: max(0, int(entity_md_limit))]

        ent_system = (
            "You extract knowledge ENTITIES from textbook/technical content. "
            "Do NOT output relations. "
            "Only use allowed entity_type: "
            "Concept|Algorithm|DataStructure|Technology|Theory|Formula|Method|Person. "
            "Include aliases and optional domain. "
            "evidence_quote MUST be a verbatim substring copied from the Source markdown "
            "(same characters); never paraphrase. Prefer entities with evidence_quote. "
            "Cover the whole source, not only the opening. "
            "Respond with ONLY JSON: {\"title\":\"...\",\"entities\":[...]} "
            "each entity: {name, entity_type, description, aliases, domain, evidence_quote}."
        )
        ent_user = (
            f"Document title: {unified_document.get('title')}\n\n"
            f"Source markdown:\n```markdown\n{entity_markdown}\n```\n\n"
            "Extract entities now. JSON only; no relations."
        )
        ent_messages = [
            {"role": "system", "content": ent_system},
            {"role": "user", "content": ent_user},
        ]

        try:
            ent_raw, entity_model = self._chat_json(
                "graph_entities",
                ent_messages,
                temperature=float(options.get("temperature", 0.1)),
                max_tokens=int(options.get("entity_max_tokens") or 131072),
                timeout=timeout,
            )
            entities_parsed = BookEntitiesOnly.model_validate(ent_raw)
        except ModelRouteExhausted as exc:
            raise DoclingGraphError(f"entity extraction exhausted: {exc}") from exc
        except Exception as exc:  # noqa: BLE001
            raise DoclingGraphError(f"entity extraction failed: {exc}") from exc

        entities = [e.model_dump() for e in entities_parsed.entities]
        if not entities:
            raise DoclingGraphError("entity extraction returned no entities")

        # ---- Phase 2: relations over fixed entity list (RR + failover) ----
        relation_models_out: list[Any] = []
        relation_model = ""
        context_text: str | None = None
        min_relations = 0
        if ensure_llm_ready_for_slot("graph_relations"):
            catalog = [
                {
                    "name": e.get("name"),
                    "entity_type": e.get("entity_type"),
                    "description": (e.get("description") or "")[:160],
                }
                for e in entities
                if e.get("name")
            ]
            rel_system = (
                "You ONLY extract relations among a FIXED entity list. "
                "Do NOT invent new entity names. source_name and target_name MUST exactly "
                "match names from the list. "
                "relation_type: USES|CALLS_BEFORE|PART_OF|BELONGS_TO|EXPLAINS|IMPLEMENTS|"
                "DEPENDS_ON|IS_A|CONTRASTS_WITH|DERIVED_FROM|REQUIRES_BEFORE. "
                "Avoid RELATED_TO unless no better type fits. "
                "Infer edges from the entity catalog and the EVIDENCE BLOCKS only; each block "
                "lists the entities it mentions, so co-occurrence is strong evidence. "
                "evidence_quote MUST be copied verbatim from one EVIDENCE BLOCK; never invent. "
                "Return ONLY JSON: {\"relations\":[...]} with non-empty relations when possible. "
                "each item: {source_name, target_name, relation_type, description, evidence_quote}."
            )
            context_text = _resolve_relation_context(options, entities)
            if context_text:
                source_section = (
                    "EVIDENCE BLOCKS (entity occurrence snippets; the ONLY source you may cite):\n"
                    f"{context_text}"
                )
            else:
                source_section = f"Source markdown:\n```markdown\n{markdown}\n```"
            rel_user = (
                f"Book: {unified_document.get('title')}\n\n"
                f"FIXED entities ({len(catalog)}):\n{json.dumps(catalog, ensure_ascii=False)}\n\n"
                f"{source_section}\n\n"
                "Infer as many precise relations as the evidence supports; "
                "output JSON with relations only."
            )
            rel_messages = [
                {"role": "system", "content": rel_system},
                {"role": "user", "content": rel_user},
            ]
            min_relations = int(
                options.get("relation_min_count") or max(12, len(entities) // 6)
            )
            try:
                rel_raw, relation_model = self._chat_json_relations(
                    "graph_relations",
                    rel_messages,
                    temperature=float(options.get("relation_temperature", 0.1)),
                    max_tokens=int(options.get("relation_max_tokens") or 32768),
                    timeout=timeout,
                    min_relations=min_relations,
                )
                relation_models_out = list(
                    BookRelationsOnly.model_validate(rel_raw).relations
                )
            except ModelRouteExhausted as exc:
                relation_model = f"exhausted:{exc}"
            except Exception as exc:  # noqa: BLE001
                relation_model = f"failed:{exc}"

        structured = BookKnowledgeGraph(
            title=entities_parsed.title or str(unified_document.get("title") or ""),
            entities=entities_parsed.entities,
            relations=relation_models_out,
        )

        try:
            import litellm

            engine_version = getattr(litellm, "__version__", None)
        except Exception:
            engine_version = None

        return graph_from_structured(
            structured.model_dump(),
            markdown=markdown,
            schema_version=schema_version,
            engine_version=engine_version,
            meta={
                "provider": self._provider,
                "backend": "model_router_two_phase",
                "entity_model": entity_model,
                "relation_model": relation_model,
                "entity_count": len(entities),
                "relation_count": len(structured.relations or []),
                "relation_context": "entity_blocks" if context_text else "full_markdown",
                "relation_context_chars": len(context_text or ""),
                "relation_min_count": min_relations,
            },
        )

    def extract_relations(
        self,
        unified_document: dict[str, Any],
        entities: list[dict[str, Any]],
        *,
        schema_version: str = "v2",
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Relation-only extract over a FIXED entity list (skip entity phase)."""
        from backend.adapters.docling_graph.templates import (
            BookEntitiesOnly,
            BookKnowledgeGraph,
            BookRelationsOnly,
            ExtractedEntity,
        )
        from backend.services.model_router import (
            ModelRouteExhausted,
            ensure_llm_ready_for_slot,
        )

        if not self.health():
            raise DoclingGraphError(
                "Docling-Graph LLM is not configured (set OmniRoute / DEEPSEEK_API_KEY)"
            )
        self._ensure_env()
        options = options or {}
        schema_version = schema_version or "v2"
        timeout = float(options.get("timeout") or 3600.0)

        if not entities:
            raise DoclingGraphError("relations-only extract requires a non-empty entity list")
        if not ensure_llm_ready_for_slot("graph_relations"):
            raise DoclingGraphError("graph_relations slot has no usable LLM credentials")

        markdown = unified_document_to_markdown(unified_document)
        if len(markdown.strip()) < 20:
            raise DoclingGraphError("unified document has insufficient text for extraction")

        # Keep entity fields for keying; drop evidence_quote so we don't re-write entity evidence.
        allowed_types = {
            "Concept",
            "Algorithm",
            "DataStructure",
            "Technology",
            "Theory",
            "Formula",
            "Method",
            "Person",
        }
        cleaned_entities: list[ExtractedEntity] = []
        for raw in entities:
            name = str(raw.get("name") or "").strip()
            if not name:
                continue
            et = str(raw.get("entity_type") or "Concept").strip()
            if et not in allowed_types:
                et = "Concept"
            cleaned_entities.append(
                ExtractedEntity(
                    name=name,
                    entity_type=et,  # type: ignore[arg-type]
                    description=raw.get("description"),
                    aliases=[str(a) for a in (raw.get("aliases") or []) if str(a).strip()],
                    domain=raw.get("domain"),
                    evidence_quote=None,
                )
            )
        if not cleaned_entities:
            raise DoclingGraphError("relations-only extract: no valid entity names")

        catalog = [
            {
                "name": e.name,
                "entity_type": e.entity_type,
                "description": (e.description or "")[:160],
            }
            for e in cleaned_entities
        ]
        rel_system = (
            "You ONLY extract relations among a FIXED entity list. "
            "Do NOT invent new entity names. source_name and target_name MUST exactly "
            "match names from the list. "
            "relation_type: USES|CALLS_BEFORE|PART_OF|BELONGS_TO|EXPLAINS|IMPLEMENTS|"
            "DEPENDS_ON|IS_A|CONTRASTS_WITH|DERIVED_FROM|REQUIRES_BEFORE. "
            "Avoid RELATED_TO unless no better type fits. "
            "Infer edges from the entity catalog and the EVIDENCE BLOCKS only; each block "
            "lists the entities it mentions, so co-occurrence is strong evidence. "
            "evidence_quote MUST be copied verbatim from one EVIDENCE BLOCK; never invent. "
            "Return ONLY JSON: {\"relations\":[...]} with non-empty relations when possible. "
            "Aim for many high-quality edges covering the whole book. "
            "each item: {source_name, target_name, relation_type, description, evidence_quote}."
        )
        context_text = _resolve_relation_context(options, [e.model_dump() for e in cleaned_entities])
        if context_text:
            source_section = (
                "EVIDENCE BLOCKS (entity occurrence snippets; the ONLY source you may cite):\n"
                f"{context_text}"
            )
        else:
            source_section = f"Source markdown:\n```markdown\n{markdown}\n```"
        rel_user = (
            f"Book: {unified_document.get('title')}\n\n"
            f"FIXED entities ({len(catalog)}):\n{json.dumps(catalog, ensure_ascii=False)}\n\n"
            f"{source_section}\n\n"
            "Infer as many precise relations as the evidence supports; output JSON with relations only."
        )
        rel_messages = [
            {"role": "system", "content": rel_system},
            {"role": "user", "content": rel_user},
        ]
        min_relations = int(
            options.get("relation_min_count") or max(12, len(cleaned_entities) // 6)
        )
        try:
            rel_raw, relation_model = self._chat_json_relations(
                "graph_relations",
                rel_messages,
                temperature=float(options.get("relation_temperature", 0.1)),
                max_tokens=int(options.get("relation_max_tokens") or 32768),
                timeout=timeout,
                min_relations=min_relations,
            )
            relation_models_out = list(
                BookRelationsOnly.model_validate(rel_raw).relations
            )
        except ModelRouteExhausted as exc:
            raise DoclingGraphError(f"relation extraction exhausted: {exc}") from exc
        except Exception as exc:  # noqa: BLE001
            raise DoclingGraphError(f"relation extraction failed: {exc}") from exc

        entities_parsed = BookEntitiesOnly(
            title=str(unified_document.get("title") or ""),
            entities=cleaned_entities,
        )
        structured = BookKnowledgeGraph(
            title=entities_parsed.title,
            entities=entities_parsed.entities,
            relations=relation_models_out,
        )
        try:
            import litellm

            engine_version = getattr(litellm, "__version__", None)
        except Exception:
            engine_version = None

        return graph_from_structured(
            structured.model_dump(),
            markdown=markdown,
            schema_version=schema_version,
            engine_version=engine_version,
            meta={
                "provider": self._provider,
                "backend": "model_router_relations_only",
                "entity_model": "fixed_from_db",
                "relation_model": relation_model,
                "entity_count": len(cleaned_entities),
                "relation_count": len(structured.relations or []),
                "mode": "relations_only",
                "relation_context": "entity_blocks" if context_text else "full_markdown",
                "relation_context_chars": len(context_text or ""),
                "relation_min_count": min_relations,
            },
        )


class StubDoclingGraphClient(DoclingGraphClient):
    """Disabled client when LLM credentials are missing."""

    def extract(
        self,
        unified_document: dict[str, Any],
        *,
        schema_version: str = "v1",
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raise DoclingGraphError("Docling-Graph LLM is not configured")

    def extract_relations(
        self,
        unified_document: dict[str, Any],
        entities: list[dict[str, Any]],
        *,
        schema_version: str = "v2",
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raise DoclingGraphError("Docling-Graph LLM is not configured")

    def health(self) -> bool:
        return False


def get_docling_graph_client() -> DoclingGraphClient:
    client = LocalDoclingGraphClient()
    if client.health():
        return client
    return StubDoclingGraphClient()


def dump_extract_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
