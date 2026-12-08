"""Model orchestration settings API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.core.response import fail, ok
from backend.services.model_routes import (
    SLOT_DEFS,
    describe_slots,
    get_model_routes,
    save_model_routes,
)

router = APIRouter(prefix="/model-routes", tags=["model-routes"])


class SlotUpdate(BaseModel):
    models: list[str] = Field(default_factory=list)
    enabled: bool = True


class ModelRoutesUpdate(BaseModel):
    slots: dict[str, SlotUpdate]


@router.get("")
def get_routes() -> dict[str, Any]:
    cfg = get_model_routes()
    return ok(
        {
            "updated_at": cfg.get("updated_at"),
            "source": cfg.get("source"),
            "slot_defs": SLOT_DEFS,
            "slots": describe_slots(),
        }
    )


@router.put("")
def put_routes(body: ModelRoutesUpdate) -> dict[str, Any]:
    known = {s["id"] for s in SLOT_DEFS}
    unknown = [k for k in body.slots.keys() if k not in known]
    if unknown:
        return JSONResponse(
            status_code=400,
            content=fail(f"unknown slots: {', '.join(unknown)}", code=400),
        )
    payload = {
        "slots": {
            sid: {"models": item.models, "enabled": item.enabled}
            for sid, item in body.slots.items()
        }
    }
    # Merge with existing so partial updates keep other slots
    current = get_model_routes()
    merged_slots = dict(current.get("slots") or {})
    for sid, item in payload["slots"].items():
        merged_slots[sid] = item
    saved = save_model_routes({"slots": merged_slots})
    return ok(
        {
            "updated_at": saved.get("updated_at"),
            "source": saved.get("source"),
            "slot_defs": SLOT_DEFS,
            "slots": describe_slots(),
        }
    )


@router.post("/reset")
def reset_routes() -> dict[str, Any]:
    from backend.services.model_routes import reset_model_routes

    saved = reset_model_routes()
    return ok(
        {
            "updated_at": saved.get("updated_at"),
            "source": saved.get("source"),
            "slot_defs": SLOT_DEFS,
            "slots": describe_slots(),
        }
    )


@router.post("/apply-recommended")
def apply_recommended() -> dict[str, Any]:
    """Apply free OmniRoute-first chains with local DeepSeek API key as last resort."""
    from backend.services.model_routes import apply_recommended_routes

    saved = apply_recommended_routes()
    return ok(
        {
            "updated_at": saved.get("updated_at"),
            "source": saved.get("source"),
            "slot_defs": SLOT_DEFS,
            "slots": describe_slots(),
            "note": (
                "provider/model → OmniRoute；local/* → DEEPSEEK_API_KEY；"
                "embedding/vision 保持环境变量模型"
            ),
        }
    )
