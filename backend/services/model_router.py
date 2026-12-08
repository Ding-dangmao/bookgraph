"""Call models by slot: round-robin among remote free models + failover.

Behavior:
1. Each new request starts at the next remote model (Redis RR) — load spread.
2. On failure, the *same* request continues through the remaining remotes (补上).
3. ``local/*`` / bare ids are NEVER in the RR pool; only tried after all remotes fail.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from backend.core.config import get_settings
from backend.core.redis_client import get_redis
from backend.services.model_routes import resolve_model_chain

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {402, 403, 408, 429, 500, 502, 503, 504}
RR_KEY_PREFIX = "bookgraph:model_rr:"
# Ids like "llamacpp/qwen4-35b" hit the local llama.cpp server (OpenAI-compatible).
LLAMACPP_PREFIX = "llamacpp/"


class RetryableModelError(RuntimeError):
    def __init__(self, model: str, message: str, status: int | None = None):
        super().__init__(message)
        self.model = model
        self.status = status


class ModelRouteExhausted(RuntimeError):
    def __init__(self, slot: str, errors: list[str]):
        detail = "; ".join(errors[-5:]) if errors else "no models"
        super().__init__(f"slot={slot} exhausted: {detail}")
        self.slot = slot
        self.errors = errors


def _omni_base() -> str:
    return (get_settings().embedding_base_url or "").rstrip("/")


def _omni_headers() -> dict[str, str]:
    key = (get_settings().embedding_api_key or "").strip()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _is_llamacpp(model_id: str) -> bool:
    """``llamacpp/<name>`` → local llama.cpp server, never part of the RR pool."""
    return (model_id or "").strip().lower().startswith(LLAMACPP_PREFIX)


def _llamacpp_base() -> str:
    base = (get_settings().summary_local_base_url or "").strip().rstrip("/")
    if not base:
        raise RuntimeError(
            "SUMMARY_LOCAL_BASE_URL 未配置：本地 llama.cpp 的 OpenAI 兼容地址缺失"
        )
    return base


def _chat_via_llamacpp(
    model: str,
    messages: list[dict[str, Any]],
    *,
    temperature: float,
    max_tokens: int,
    response_format: dict[str, Any] | None,
    timeout: float | None,
) -> str:
    """OpenAI-compatible call against the local llama.cpp server."""
    settings = get_settings()
    name = (model or "").split("/", 1)[-1].strip() or settings.summary_local_model
    url = f"{_llamacpp_base()}/chat/completions"
    payload: dict[str, Any] = {
        "model": name,
        "messages": messages,
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
        "stream": False,
        # Reuse the KV prefix across repair calls with the same system prompt.
        "cache_prompt": True,
    }
    if response_format:
        payload["response_format"] = response_format
    effort = (getattr(settings, "summary_local_reasoning", "") or "").strip()
    if effort:
        # "none" keeps the thinking block out of the token budget entirely.
        payload["reasoning_effort"] = effort
    wait = float(timeout or settings.summary_local_timeout_sec or 240.0)
    name_attempts = 0
    while True:
        name_attempts += 1
        try:
            with httpx.Client(timeout=wait) as client:
                r = client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise RetryableModelError(name, f"network: {exc}") from exc
        if r.status_code >= 400:
            raise RetryableModelError(
                name, f"HTTP {r.status_code}: {r.text[:240]}", r.status_code
            )
        try:
            data = r.json()
        except ValueError as exc:
            raise RetryableModelError(name, f"bad json: {exc}") from exc
        message = ((data.get("choices") or [{}])[0].get("message") or {})
        content = (message.get("content") or "").strip()
        if content:
            return content
        # Empty content usually means reasoning ate the whole token budget.
        if name_attempts < 2 and payload["max_tokens"] < 4096:
            payload["max_tokens"] = min(4096, payload["max_tokens"] * 2)
            continue
        raise RetryableModelError(
            name, (data.get("error") or {}).get("message") or "empty content"
        )


def _is_local_llm(model_id: str) -> bool:
    """local/* or bare id (no provider/) → LiteLLM / DEEPSEEK_API_KEY / Ollama."""
    mid = (model_id or "").strip()
    if not mid:
        return False
    if mid.startswith(("local/", "litellm/")):
        return True
    # Bare names: deepseek-v4-flash, qwen3.5:9b — not OmniRoute provider/model
    if "/" not in mid:
        return True
    return False


def _should_use_omni(model_id: str) -> bool:
    """OmniRoute OpenAI-compatible HTTP for provider/model ids from usable catalog."""
    if _is_local_llm(model_id):
        return False
    base = _omni_base()
    key = (get_settings().embedding_api_key or "").strip()
    return bool(base and key)


def _effective_temperature(model_id: str, requested: float) -> float:
    """Some gateways (e.g. Subq) only accept temperature=1."""
    mid = (model_id or "").lower()
    if "subq" in mid:
        return 1.0
    return float(requested)


def _chat_via_omni(
    model: str,
    messages: list[dict[str, Any]],
    *,
    temperature: float,
    max_tokens: int,
    response_format: dict[str, Any] | None,
    timeout: float,
) -> str:
    base = _omni_base()
    url = f"{base}/v1/chat/completions"
    temp = _effective_temperature(model, temperature)

    def _once(use_temp: float, use_rf: dict[str, Any] | None) -> str:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": use_temp,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if use_rf:
            payload["response_format"] = use_rf
        try:
            with httpx.Client(timeout=timeout, headers=_omni_headers()) as client:
                r = client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise RetryableModelError(model, f"network: {exc}") from exc

        if r.status_code in RETRYABLE_STATUS:
            raise RetryableModelError(
                model, f"HTTP {r.status_code}: {r.text[:240]}", r.status_code
            )
        if r.status_code >= 400:
            raise RetryableModelError(
                model, f"HTTP {r.status_code}: {r.text[:240]}", r.status_code
            )

        data = r.json()
        content = (
            ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        ).strip()
        if not content:
            err = (data.get("error") or {}).get("message") or "empty content"
            raise RetryableModelError(model, err)
        return content

    try:
        return _once(temp, response_format)
    except RetryableModelError as exc:
        msg = str(exc).lower()
        # Retry once: force temp=1 and/or drop response_format for picky models.
        if exc.status == 400 or "temperature" in msg or "empty content" in msg:
            try:
                return _once(1.0 if "temperature" in msg or "subq" in model.lower() else temp, None)
            except RetryableModelError:
                raise exc from None
        raise


def _chat_via_litellm(
    model: str,
    messages: list[dict[str, Any]],
    *,
    temperature: float,
    max_tokens: int,
    response_format: dict[str, Any] | None,
) -> str:
    from litellm import completion

    from backend.services.knowledge_enrich import _ensure_llm_env, _litellm_model_name

    provider, env_model = _ensure_llm_env()
    raw = (model or "").strip()
    if raw.startswith("local/"):
        raw = raw[len("local/") :]
    elif raw.startswith("litellm/"):
        raw = raw[len("litellm/") :]

    # Explicit litellm provider prefix, or map bare name via DOCLING_GRAPH_PROVIDER
    if raw.startswith(("deepseek/", "openai/")):
        model_name = raw
    elif "/" in raw:
        model_name = raw
    else:
        model_name = _litellm_model_name(provider, raw or env_model)

    kwargs: dict[str, Any] = {
        "model": model_name,
        "messages": messages,
        "temperature": _effective_temperature(model, temperature),
        "max_tokens": max_tokens,
    }
    if response_format:
        kwargs["response_format"] = response_format
    try:
        resp = completion(**kwargs)
    except Exception as exc:  # noqa: BLE001
        raise RetryableModelError(model_name, str(exc)) from exc
    content = (resp.choices[0].message.content or "").strip()
    if not content:
        raise RetryableModelError(model_name, "empty content")
    return content


def _split_remote_local(chain: list[str]) -> tuple[list[str], list[str]]:
    remote: list[str] = []
    local: list[str] = []
    for mid in chain:
        if _is_llamacpp(mid) or _is_local_llm(mid):
            local.append(mid)
        else:
            remote.append(mid)
    return remote, local


def _round_robin_remote(slot: str, remote: list[str]) -> list[str]:
    """Rotate start index for load balancing; does not include local models."""
    if not remote:
        return []
    if len(remote) == 1:
        return list(remote)
    start = 0
    try:
        n = int(get_redis().incr(f"{RR_KEY_PREFIX}{slot}"))
        start = (n - 1) % len(remote)
    except Exception as exc:  # noqa: BLE001
        logger.debug("model RR redis unavailable slot=%s: %s", slot, exc)
    return remote[start:] + remote[:start]


def build_attempt_order(slot: str, chain: list[str] | None = None) -> list[str]:
    """Remote models RR-rotated, then local fallbacks (never RR'd)."""
    chain = list(chain or resolve_model_chain(slot))
    remote, local = _split_remote_local(chain)
    return _round_robin_remote(slot, remote) + local


def pick_rr_model(slot: str, *, exclude: set[str] | None = None) -> str | None:
    """Next model for slot via Redis RR, skipping ``exclude``. None if none left."""
    chain = resolve_model_chain(slot)
    if not chain:
        return None
    order = build_attempt_order(slot, chain)
    skip = exclude or set()
    for model in order:
        if model and model not in skip:
            return model
    return None


def chat_one_model(
    model: str,
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    response_format: dict[str, Any] | None = None,
    timeout: float | None = None,
) -> str:
    """Call exactly one model id (no failover). Raises RetryableModelError on failure."""
    settings = get_settings()
    timeout = float(timeout or max(60.0, settings.embedding_timeout_sec or 60.0))
    if _is_llamacpp(model):
        return _chat_via_llamacpp(
            model,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            timeout=timeout,
        )
    if _should_use_omni(model):
        return _chat_via_omni(
            model,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            timeout=timeout,
        )
    return _chat_via_litellm(
        model,
        messages,
        temperature=temperature,
        max_tokens=max_tokens,
        response_format=response_format,
    )


def chat_with_failover(
    slot: str,
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    response_format: dict[str, Any] | None = None,
    timeout: float | None = None,
) -> tuple[str, str]:
    """
    Round-robin among remote models; on failure continue same request on next.
    Local DeepSeek only after all remotes fail. Returns (content, model_used).
    """
    chain = resolve_model_chain(slot)
    if not chain:
        raise ModelRouteExhausted(slot, ["no models configured"])

    order = build_attempt_order(slot, chain)
    errors: list[str] = []

    for model in order:
        try:
            content = chat_one_model(
                model,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                timeout=timeout,
            )
            if errors:
                logger.info(
                    "slot=%s request recovered model=%s after %s fails (补上)",
                    slot,
                    model,
                    len(errors),
                )
            return content, model
        except RetryableModelError as exc:
            msg = f"{exc.model}: {exc}"
            errors.append(msg)
            logger.warning("slot=%s failover skip %s", slot, msg)
            continue
        except Exception as exc:  # noqa: BLE001
            msg = f"{model}: {exc}"
            errors.append(msg)
            logger.warning("slot=%s failover skip %s", slot, msg)
            continue

    raise ModelRouteExhausted(slot, errors)


def embed_with_failover(texts: list[str]) -> tuple[list[list[float]], str]:
    """RR + failover for embedding slot. Returns (vectors, model_used)."""
    from backend.services.embedding_client import EmbeddingError, _auth_headers

    chain = resolve_model_chain("embedding")
    if not chain:
        raise EmbeddingError("no embedding models configured")

    settings = get_settings()
    base = (settings.embedding_base_url or "").rstrip("/")
    if not base:
        raise EmbeddingError("EMBEDDING_BASE_URL is not configured")

    cleaned = [(t or "").strip() or " " for t in texts]
    if not cleaned:
        return [], chain[0]

    dim = settings.embedding_dim
    headers = _auth_headers()
    errors: list[str] = []
    order = build_attempt_order("embedding", chain)

    for model in order:
        payload = {"model": model, "input": cleaned}
        try:
            with httpx.Client(timeout=settings.embedding_timeout_sec, headers=headers) as client:
                r = client.post(f"{base}/v1/embeddings", json=payload)
                if r.status_code == 404:
                    r = client.post(f"{base}/embed", json={"inputs": cleaned})
                if r.status_code in RETRYABLE_STATUS:
                    raise RetryableModelError(model, f"HTTP {r.status_code}", r.status_code)
                r.raise_for_status()
                data = r.json()
        except RetryableModelError as exc:
            errors.append(str(exc))
            logger.warning("embedding failover skip %s", exc)
            continue
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{model}: {exc}")
            logger.warning("embedding failover skip %s: %s", model, exc)
            continue

        vectors: list[list[float]] = []
        if isinstance(data, dict) and "data" in data:
            items = sorted(data["data"], key=lambda x: x.get("index", 0))
            vectors = [list(item["embedding"]) for item in items]
        elif isinstance(data, list):
            vectors = [list(v) for v in data]
        else:
            errors.append(f"{model}: bad response shape")
            continue

        if len(vectors) != len(cleaned):
            errors.append(f"{model}: count mismatch")
            continue
        bad_dim = next((i for i, v in enumerate(vectors) if len(v) != dim), None)
        if bad_dim is not None:
            errors.append(f"{model}: dim mismatch at {bad_dim}")
            continue
        if errors:
            logger.info(
                "embedding recovered model=%s after %s fails (补上)",
                model,
                len(errors),
            )
        return vectors, model

    raise EmbeddingError(f"embedding exhausted: {'; '.join(errors[-5:])}")


def vision_model_chain(tier: str) -> list[str]:
    """Vision models are local Ollama — keep configured order (no Omni RR)."""
    slot = "vision_complex" if tier == "complex" else "vision_batch"
    return resolve_model_chain(slot)


def ensure_llm_ready_for_slot(slot: str) -> bool:
    """True if we can attempt calls (Omni key or DeepSeek/OpenAI key)."""
    settings = get_settings()
    if (settings.embedding_api_key or "").strip() and _omni_base():
        return bool(resolve_model_chain(slot))
    if (settings.deepseek_api_key or settings.openai_api_key or os.environ.get("DEEPSEEK_API_KEY")):
        return bool(resolve_model_chain(slot))
    return False


__all__ = [
    "ModelRouteExhausted",
    "RetryableModelError",
    "build_attempt_order",
    "chat_one_model",
    "chat_with_failover",
    "embed_with_failover",
    "ensure_llm_ready_for_slot",
    "pick_rr_model",
    "vision_model_chain",
]
