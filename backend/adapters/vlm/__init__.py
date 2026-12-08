"""OpenAI-compatible vision-language model adapters."""

from backend.adapters.vlm.client import VlmClient, VlmError, get_vlm_client

__all__ = ["VlmClient", "VlmError", "get_vlm_client"]
