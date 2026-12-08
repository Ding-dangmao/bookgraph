"""Health ping task for worker verification."""

from backend.workers.celery_app import celery_app


@celery_app.task(name="bookgraph.ping")
def ping() -> dict:
    return {"ok": True, "service": "worker"}