"""Health and readiness endpoints."""

from fastapi import APIRouter

from backend.core.config import get_settings
from backend.core.database import check_database
from backend.core.minio_client import check_minio
from backend.core.redis_client import check_redis
from backend.core.response import ok
from backend.schemas.health import DependencyStatus, HealthData
from backend.services import nacos_register

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    settings = get_settings()
    deps = DependencyStatus(
        database=check_database(),
        redis=check_redis(),
        minio=check_minio(),
    )
    healthy = deps.database and deps.redis and deps.minio
    data = HealthData(
        status="ok" if healthy else "degraded",
        app=settings.app_name,
        env=settings.app_env,
        dependencies=deps,
    )
    payload = data.model_dump()
    payload["nacos"] = {
        "enabled": settings.nacos_enabled,
        "service": settings.nacos_service_name,
        **nacos_register.status(),
    }
    payload["topc_account_configured"] = bool(
        settings.topc_account_base_url and settings.topc_account_api_key
    )
    return ok(payload)


@router.get("/api/ready")
def ready() -> dict:
    deps = DependencyStatus(
        database=check_database(),
        redis=check_redis(),
        minio=check_minio(),
    )
    if not (deps.database and deps.redis and deps.minio):
        return {
            "code": 1,
            "message": "not ready",
            "data": deps.model_dump(),
        }
    return ok({"ready": True, "dependencies": deps.model_dump()})