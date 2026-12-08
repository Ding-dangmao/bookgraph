"""OpenAI-compatible VLM client (Ollama / vLLM / llama.cpp server)."""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from backend.core.config import get_settings

logger = logging.getLogger(__name__)


class VlmError(RuntimeError):
    """Raised when the vision model call fails."""


class _NativeUnavailable(RuntimeError):
    """Native Ollama /api/chat not usable — fall back to OpenAI-compatible."""


@dataclass
class VlmChatResult:
    content: str
    model: str
    raw: dict[str, Any]


class VlmClient:
    """Thin chat/completions client with optional image parts.

    Prefers Ollama's native ``/api/chat`` when available: its OpenAI-compatible
    surface silently ignores ``think: false``, so Qwen3.5 prepends a
    ``Thinking Process:`` block and callers never get parsable JSON.
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_sec: float | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.vision_base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.vision_api_key
        self.timeout_sec = float(
            timeout_sec if timeout_sec is not None else settings.vision_timeout_sec
        )
        self.native_api = bool(getattr(settings, "vision_native_api", True))
        self._ollama_root: str | None = None
        self._ollama_checked = False

    # ---- endpoint discovery -------------------------------------------------
    def _ollama_root_url(self) -> str | None:
        """Root URL of the Ollama daemon, or None when the backend is not Ollama."""
        if self._ollama_checked:
            return self._ollama_root
        self._ollama_checked = True
        if not self.native_api:
            return None
        root = self.base_url
        if root.endswith("/v1"):
            root = root[: -len("/v1")]
        try:
            with httpx.Client(timeout=6.0) as client:
                res = client.get(f"{root}/api/version")
            if res.status_code == 200 and isinstance(res.json(), dict):
                self._ollama_root = root
                logger.info("vlm native ollama api detected at %s", root)
                return root
        except Exception:  # noqa: BLE001
            pass
        logger.info("vlm native api unavailable at %s; using OpenAI-compatible", root)
        return None

    def health(self) -> bool:
        try:
            with httpx.Client(timeout=8.0) as client:
                res = client.get(
                    f"{self.base_url}/models",
                    headers=self._headers(),
                )
            return res.status_code < 500
        except Exception:  # noqa: BLE001
            return False

    def list_models(self) -> list[str]:
        try:
            with httpx.Client(timeout=8.0) as client:
                res = client.get(
                    f"{self.base_url}/models",
                    headers=self._headers(),
                )
            if res.status_code >= 400:
                return []
            body = res.json()
            rows = body.get("data") if isinstance(body, dict) else None
            if not isinstance(rows, list):
                return []
            out: list[str] = []
            for row in rows:
                if isinstance(row, dict) and row.get("id"):
                    out.append(str(row["id"]))
            return out
        except Exception:  # noqa: BLE001
            return []

    def chat(
        self,
        *,
        model: str,
        system: str,
        user_text: str,
        image_bytes: bytes | None = None,
        image_mime: str = "image/jpeg",
        temperature: float = 0.2,
        max_tokens: int = 2500,
    ) -> VlmChatResult:
        root = self._ollama_root_url()
        if root:
            try:
                return self._chat_native(
                    root,
                    model=model,
                    system=system,
                    user_text=user_text,
                    image_bytes=image_bytes,
                    image_mime=image_mime,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            except _NativeUnavailable as exc:
                logger.warning("vlm native chat failed (%s); falling back to /v1", exc)
        return self._chat_openai(
            model=model,
            system=system,
            user_text=user_text,
            image_bytes=image_bytes,
            image_mime=image_mime,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    def _chat_native(
        self,
        root: str,
        *,
        model: str,
        system: str,
        user_text: str,
        image_bytes: bytes | None,
        image_mime: str,
        temperature: float,
        max_tokens: int,
    ) -> VlmChatResult:
        """Ollama /api/chat — ``think: false`` actually disables the CoT block."""
        user_msg: dict[str, Any] = {"role": "user", "content": user_text}
        if image_bytes:
            user_msg["images"] = [base64.b64encode(image_bytes).decode("ascii")]
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "system", "content": system}, user_msg],
            "stream": False,
            "think": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        timeout = httpx.Timeout(
            self.timeout_sec, connect=15.0, write=120.0, read=self.timeout_sec
        )
        try:
            with httpx.Client(timeout=timeout) as client:
                res = client.post(f"{root}/api/chat", json=payload)
        except Exception as exc:  # noqa: BLE001
            raise _NativeUnavailable(str(exc)) from exc
        if res.status_code >= 400:
            # 404 ⇒ not really Ollama (or too old); anything else is a real error.
            if res.status_code == 404:
                raise _NativeUnavailable(f"HTTP 404 {res.text[:200]}")
            raise VlmError(f"VLM HTTP {res.status_code}: {res.text[:800]}")
        body = res.json()
        msg = body.get("message") if isinstance(body, dict) else None
        text = ""
        if isinstance(msg, dict):
            text = str(msg.get("content") or "").strip()
            if not text:
                # think=false ignored by an older daemon: keep the tail, callers
                # strip the reasoning preamble before parsing JSON.
                text = str(msg.get("thinking") or "").strip()
        return VlmChatResult(
            content=text,
            model=str(body.get("model") or model),
            raw=body if isinstance(body, dict) else {},
        )

    def _chat_openai(
        self,
        *,
        model: str,
        system: str,
        user_text: str,
        image_bytes: bytes | None,
        image_mime: str,
        temperature: float,
        max_tokens: int,
    ) -> VlmChatResult:
        content: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
        if image_bytes:
            b64 = base64.b64encode(image_bytes).decode("ascii")
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{image_mime};base64,{b64}"},
                }
            )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ]
        # think=false: Qwen3.5 via Ollama still may emit reasoning; raise max_tokens
        # so content JSON is not starved. chat_template_kwargs helps some servers.
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            "think": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        timeout = httpx.Timeout(
            self.timeout_sec, connect=15.0, write=120.0, read=self.timeout_sec
        )
        try:
            with httpx.Client(timeout=timeout) as client:
                res = client.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers(),
                    json=payload,
                )
        except Exception as exc:  # noqa: BLE001
            raise VlmError(f"VLM request failed: {exc}") from exc
        if res.status_code >= 400:
            raise VlmError(f"VLM HTTP {res.status_code}: {res.text[:800]}")
        body = res.json()
        try:
            msg = body["choices"][0]["message"]
            text = msg.get("content") if isinstance(msg, dict) else None
            if not (text or "").strip() and isinstance(msg, dict):
                # Some Qwen/Ollama builds put the whole answer under reasoning.
                text = msg.get("reasoning") or msg.get("reasoning_content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise VlmError(f"unexpected VLM payload: {body!r}"[:500]) from exc
        return VlmChatResult(
            content=str(text or "").strip(),
            model=str(body.get("model") or model),
            raw=body if isinstance(body, dict) else {},
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers


def get_vlm_client() -> VlmClient:
    return VlmClient()
