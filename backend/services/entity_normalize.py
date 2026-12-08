"""Lightweight entity normalization and in-run merge (no external embeddings)."""

from __future__ import annotations

import re
from typing import Any

_SUFFIX_RE = re.compile(
    r"(协议|函数|方法|算法|结构|技术|理论|公式|接口|类|模块)$",
)
_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")


def normalize_display_name(name: str) -> str:
    return " ".join((name or "").strip().split())


def canonical_name(name: str) -> str:
    text = normalize_display_name(name).lower()
    text = _PAREN_RE.sub("", text)
    text = _SUFFIX_RE.sub("", text)
    text = re.sub(r"[^\w\u4e00-\u9fff\s.+#\-_/]", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def _merge_aliases(*lists: list[Any] | None) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for lst in lists:
        for item in lst or []:
            alias = normalize_display_name(str(item))
            if not alias:
                continue
            key = alias.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(alias)
    return out


def _desc_similarity(a: str | None, b: str | None) -> float:
    if not a or not b:
        return 0.0
    ta = set(re.findall(r"[\w\u4e00-\u9fff]+", a.lower()))
    tb = set(re.findall(r"[\w\u4e00-\u9fff]+", b.lower()))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def normalize_extraction_nodes(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge duplicate nodes in one extraction run by (type, canonical).

    Same name + different types are kept separate. Same type with very
    dissimilar descriptions are kept as pending review duplicates (rare).
    """
    buckets: dict[str, dict[str, Any]] = {}
    pending_extra: list[dict[str, Any]] = []

    for node in nodes:
        name = normalize_display_name(str(node.get("name") or ""))
        if not name:
            continue
        entity_type = str(node.get("entity_type") or "Concept")
        canon = canonical_name(name) or name.lower()
        aliases = _merge_aliases(node.get("aliases"), [name])
        key = f"{canon}::{entity_type}"

        if key not in buckets:
            buckets[key] = {
                **node,
                "name": name,
                "canonical_name": canon,
                "entity_type": entity_type,
                "aliases": aliases,
                "domain": node.get("domain"),
                "confidence": node.get("confidence"),
                "review_status": node.get("review_status") or "pending",
            }
            continue

        existing = buckets[key]
        # Ambiguous same-type collision with divergent descriptions
        if _desc_similarity(existing.get("description"), node.get("description")) < 0.25 and (
            existing.get("description") and node.get("description")
        ):
            pending_extra.append(
                {
                    **node,
                    "name": name,
                    "canonical_name": canon,
                    "entity_type": entity_type,
                    "aliases": aliases,
                    "key": f"{key}::ambig::{len(pending_extra)}",
                    "review_status": "pending",
                    "confidence": min(float(node.get("confidence") or 0.5), 0.4),
                }
            )
            continue

        existing["aliases"] = _merge_aliases(existing.get("aliases"), aliases)
        if not existing.get("description") and node.get("description"):
            existing["description"] = node.get("description")
        if not existing.get("domain") and node.get("domain"):
            existing["domain"] = node.get("domain")
        conf_a = existing.get("confidence")
        conf_b = node.get("confidence")
        if conf_a is not None or conf_b is not None:
            vals = [float(c) for c in (conf_a, conf_b) if c is not None]
            existing["confidence"] = max(vals) if vals else None

    merged = list(buckets.values())
    for node in merged:
        node["key"] = f"{node['canonical_name']}::{node['entity_type']}"
    merged.extend(pending_extra)
    return merged


def remap_edge_keys(
    edges: list[dict[str, Any]],
    old_to_new: dict[str, str],
) -> list[dict[str, Any]]:
    remapped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for edge in edges:
        src = old_to_new.get(edge.get("source_key"), edge.get("source_key"))
        tgt = old_to_new.get(edge.get("target_key"), edge.get("target_key"))
        if not src or not tgt or src == tgt:
            continue
        rel = str(edge.get("relation_type") or "RELATED_TO").upper()
        key = (src, tgt, rel)
        if key in seen:
            continue
        seen.add(key)
        remapped.append({**edge, "source_key": src, "target_key": tgt, "relation_type": rel})
    return remapped


def build_key_remap(
    original_nodes: list[dict[str, Any]],
    normalized_nodes: list[dict[str, Any]],
) -> dict[str, str]:
    """Map pre-normalize keys onto post-normalize keys where possible."""
    by_type_canon: dict[str, str] = {}
    for n in normalized_nodes:
        by_type_canon[f"{n.get('canonical_name')}::{n.get('entity_type')}"] = n["key"]

    remap: dict[str, str] = {}
    for n in original_nodes:
        old_key = n.get("key")
        if not old_key:
            continue
        name = normalize_display_name(str(n.get("name") or ""))
        canon = canonical_name(name) or str(n.get("canonical_name") or "").lower()
        et = str(n.get("entity_type") or "Concept")
        new_key = by_type_canon.get(f"{canon}::{et}")
        if new_key:
            remap[old_key] = new_key
        # also map alias lookups
        for alias in n.get("aliases") or []:
            ac = canonical_name(str(alias))
            if ac and f"{ac}::{et}" in by_type_canon:
                remap[old_key] = by_type_canon[f"{ac}::{et}"]
    return remap
