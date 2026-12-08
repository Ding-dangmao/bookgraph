"""Celery application."""

from celery import Celery

from backend.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "bookgraph",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=[
        "backend.tasks.ping",
        "backend.tasks.parse",
        "backend.tasks.doclayout",
        "backend.tasks.extract",
        "backend.tasks.embeddings",
        "backend.tasks.summarize",
        "backend.tasks.restructure",
        "backend.tasks.vision",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_track_started=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    worker_concurrency=settings.celery_concurrency,
    # Queue isolation so long MinerU / graph / LLM jobs do not starve each other:
    #   parse        — MinerU + DocLayout (worker-parse)
    #   graph        — entity extract + enrich (worker-graph)
    #   restructure  — summarize / overview / rebuild (worker-restructure)
    #   vision       — Ollama VLM (worker)
    #   embed        — TEI / Infinity index (worker-embed)
    #   celery       — ping / unrouted leftovers (worker-restructure also listens)
    task_routes={
        "bookgraph.parse_book": {"queue": "parse"},
        "bookgraph.extract_book_images": {"queue": "parse"},
        "bookgraph.extract_graph": {"queue": "graph"},
        "bookgraph.restructure_book": {"queue": "restructure"},
        "bookgraph.summarize_book": {"queue": "restructure"},
        "bookgraph.annotate_book_images": {"queue": "vision"},
        "bookgraph.annotate_image_block": {"queue": "vision"},
        "bookgraph.index_embeddings": {"queue": "embed"},
        "bookgraph.ping": {"queue": "celery"},
    },
    task_default_queue="celery",
)
