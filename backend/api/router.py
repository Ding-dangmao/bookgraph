"""Aggregate API routers."""

from fastapi import APIRouter

from backend.api.auth import router as auth_router
from backend.api.books import router as books_router
from backend.api.bridge import router as bridge_router
from backend.api.chapters import router as chapters_router
from backend.api.entities import router as entities_router
from backend.api.explore import router as explore_router
from backend.api.search import router as search_router
from backend.api.tasks import router as tasks_router
from backend.api.model_routes import router as model_routes_router
from backend.api.vision import router as vision_router
from backend.core.config import get_settings

api_router = APIRouter()
settings = get_settings()

api_router.include_router(auth_router)
api_router.include_router(books_router)
api_router.include_router(tasks_router)
api_router.include_router(chapters_router)
api_router.include_router(entities_router)
api_router.include_router(explore_router)
api_router.include_router(search_router)
api_router.include_router(vision_router)
api_router.include_router(model_routes_router)
api_router.include_router(bridge_router)


@api_router.get("/ping")
def ping() -> dict:
    return {"code": 0, "message": "ok", "data": {"pong": True}}
