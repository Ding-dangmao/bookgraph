"""BookGraph FastAPI application entrypoint."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.health import router as health_router
from backend.api.router import api_router
from backend.core.async_work import run_in_thread, shutdown_executor, start_executor
from backend.core.config import get_settings
from backend.core.minio_client import ensure_bucket
from backend.core.response import fail
from backend.services import nacos_register


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    start_executor()
    # Raise AnyIO limiter so FastAPI sync ``def`` routes get enough threads.
    try:
        import anyio.to_thread

        anyio.to_thread.current_default_thread_limiter().total_tokens = max(
            8, int(settings.api_thread_workers)
        )
    except Exception:
        pass

    try:
        await run_in_thread(ensure_bucket)
    except Exception:
        # MinIO may not be ready at first boot; health endpoint will report.
        pass
    try:
        await run_in_thread(nacos_register.start)
    except Exception:
        pass
    yield
    try:
        await run_in_thread(nacos_register.stop)
    except Exception:
        pass
    shutdown_executor()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="AI Book Parsing & Knowledge Graph Platform",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router)
    app.include_router(api_router, prefix=settings.api_prefix)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request, exc: Exception):
        from fastapi.responses import JSONResponse

        return JSONResponse(
            status_code=500,
            content=fail(str(exc), code=500),
        )

    return app


app = create_app()