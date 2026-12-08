"""Application settings loaded from environment / .env."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "BookGraph"
    app_env: str = "development"
    api_prefix: str = "/api"
    cors_origins: str = (
        "http://localhost:5180,http://127.0.0.1:5180,"
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:8080,http://127.0.0.1:8080"
    )

    # Concurrency: async event loop + thread pool for sync SQLAlchemy/MinIO/HTTP.
    # Uvicorn --workers multiplies processes; each process has its own pool/DB pool.
    api_thread_workers: int = 64
    db_pool_size: int = 20
    db_max_overflow: int = 40
    uvicorn_workers: int = 2

    database_url: str = Field(
        default="postgresql+psycopg://book:book@host.docker.internal:5432/book"
    )

    redis_url: str = "redis://host.docker.internal:6379/0"
    celery_broker_url: str = "redis://host.docker.internal:6379/0"
    celery_result_backend: str = "redis://host.docker.internal:6379/1"
    celery_concurrency: int = 1
    # Max in-flight DeepSeek/LiteLLM summary calls per worker process.
    summary_llm_concurrency: int = 200
    # Token budget per summary completion. Reasoning models burn the budget on
    # hidden CoT first, so a tight cap turns into "empty content" failures.
    summary_max_tokens: int = 1200
    # Hard cap on a single summary prompt body; anything longer must be batched
    # upstream (chapter hierarchical reduce) or it is silently truncated.
    summary_max_input_chars: int = 8000
    # Chapter hierarchical summarization: parts are grouped into batches of at
    # most this many characters, each batch is summarized, then reduced.
    chapter_summary_batch_chars: int = 4500
    # Local llama.cpp (Qwen4-35B-A3B) OpenAI-compatible endpoint, reached through
    # the docker bridge proxy. Used as the last-resort summary model and for
    # offline repair runs (SUMMARY_FORCE_MODEL=llamacpp/qwen4-35b).
    summary_local_base_url: str = "http://182.28.0.1:18740/v1"
    summary_local_model: str = "qwen4-35b"
    # Non-empty → every summary/overview call goes straight to this model id,
    # bypassing the remote free-model pool (repair mode).
    summary_force_model: str = ""
    # llama.cpp serves a small number of slots; keep in-flight calls low.
    summary_local_concurrency: int = 2
    summary_local_timeout_sec: float = 240.0
    # "none" disables the model's thinking block on the local server: summaries
    # do not need CoT, and thinking burns the token budget (empty content risk).
    summary_local_reasoning: str = "none"
    # Enrich: modest parallel workers + gap so Omni quotas are not burned.
    enrich_llm_concurrency: int = 3
    enrich_llm_gap_ms: int = 400
    enrich_max_attempts_per_entity: int = 0  # 0 = 2 × model-chain length

    minio_endpoint: str = "minio:9000"
    minio_access_key: str = "bookgraph"
    minio_secret_key: str = "bookgraph_secret_change_me"
    minio_bucket: str = "bookgraph"
    minio_secure: bool = False
    minio_public_endpoint: str = "localhost:9000"

    # 0 = no upload size limit (still constrained by disk/memory/proxy)
    upload_max_mb: int = 0
    # After upload: auto-queue MinerU parse; after parse success: auto-queue graph extract
    auto_parse_on_upload: bool = True
    auto_extract_on_parse: bool = True
    auto_restructure_after_extract: bool = True
    # After parse: enqueue block embeddings immediately (embed queue; not blocked by graph/vision)
    auto_embed_on_parse: bool = True
    mineru_api_url: str = "http://mineru:8000"
    mineru_tier: str = "flash"
    mineru_ocr_mode: str = "txt"
    # empty | code_preserve — code_preserve prefers better MinerU tier + fence→CODE promotion
    mineru_default_parse_mode: str = ""
    # Preferred tier for code_preserve; adapter falls back to whatever /v1/tiers lists (often flash-only).
    mineru_code_preserve_tier: str = "standard"
    mineru_code_preserve_ocr_mode: str = "txt"
    mineru_code_preserve_tier_fallback: str = "flash,basic,standard,advanced"
    mineru_poll_interval_sec: float = 2.0
    mineru_poll_max: int = 1800
    mineru_parse_timeout_sec: int = 7200
    mineru_download_timeout_sec: int = 1800
    mineru_download_retries: int = 3
    mineru_api_key: str = ""

    # Flash/txt often drops inline math; enrich with DeepSeek OCR after MinerU.
    formula_enrich_enabled: bool = True
    formula_enrich_ocr_purpose: str = "rich_layout_recognition"
    formula_enrich_timeout_sec: int = 180
    # Skip full-document DeepSeek OCR for huge PDFs (keep MinerU text),
    # unless MinerU returned image-only pages (scanned books).
    formula_enrich_max_mb: int = 20
    formula_enrich_scanned_timeout_sec: int = 900
    formula_enrich_chunk_pages: int = 15

    docling_graph_provider: str = "deepseek"
    docling_graph_model: str = "deepseek-v4-flash"
    openai_api_key: str = ""
    deepseek_api_key: str = ""

    # P12 hybrid retrieval — OpenAI-compatible embeddings (OmniRoute / TEI)
    embedding_base_url: str = "http://host.docker.internal:8089"
    embedding_model: str = "BAAI/bge-m3"
    embedding_api_key: str = ""
    embedding_dim: int = 1024
    embedding_timeout_sec: float = 60.0
    embedding_batch_size: int = 32
    hybrid_search_enabled: bool = True
    vector_top_k: int = 40
    rrf_k: int = 60
    # Cosine distance upper bound for pgvector <=> ; BGE usually <0.5 for related.
    vector_max_distance: float = 0.55

    # Infinity hybrid FTS (RAGFlow-aligned weighted_sum; PG remains fallback)
    infinity_enabled: bool = True
    infinity_host: str = "infinity"
    infinity_port: int = 23817
    infinity_db: str = "default_db"
    infinity_table: str = "embedding_chunks"
    # RAGFlow default: vector weight 0.3 → term weight 0.7
    infinity_vector_similarity_weight: float = 0.3
    infinity_similarity_threshold: float = 0.2
    infinity_top_k: int = 40

    # P13 TOPC bridge — optional shared secret (X-Bridge-Key)
    bridge_api_key: str = ""

    # Vision annotate — OpenAI-compatible VLM (local Ollama on 4090 host)
    # Scheme A (batch): qwen3.5:9b ; Scheme B (complex): qwen3.5:27b
    vision_enabled: bool = True
    vision_base_url: str = "http://host.docker.internal:11434/v1"
    vision_api_key: str = "ollama"
    vision_batch_model: str = "qwen3.5:9b"
    vision_complex_model: str = "qwen3.5:27b"
    vision_timeout_sec: float = 180.0
    vision_max_image_edge: int = 1280
    vision_concurrency: int = 1
    # Skip MinerU scraps (thin strokes / tiny crops) before calling VLM.
    vision_skip_trivial: bool = True
    # Auto-queue Qwen vision annotate (Celery queue ``vision``) after parse/DocLayout.
    vision_auto_on_parse: bool = True
    vision_auto_limit: int = 500
    # Redis cache of VLM JSON (keyed by content_hash+model); durable copy still in Postgres.
    vision_cache_enabled: bool = True
    vision_cache_ttl_sec: int = 604800  # 7 days
    # Host path (bind-mounted) written by scripts/gpu_insurance.sh; empty = skip gate.
    vision_gpu_gate_dir: str = "/var/lib/gpu-insurance"
    # Ollama's OpenAI-compat layer ignores "think": false, so Qwen3.5 dumps its
    # chain-of-thought as content and JSON parsing fails. Use native /api/chat
    # (honours think=false) when the endpoint is Ollama; falls back automatically.
    vision_native_api: bool = True

    # DocLayout-YOLO: only DocLayout figures are stored as IMAGE blocks.
    # MinerU scraps are stripped from ZIP / not persisted when enabled.
    doclayout_enabled: bool = True
    doclayout_base_url: str = "http://host.docker.internal:18900"
    doclayout_timeout_sec: float = 3600.0
    doclayout_dpi: int = 300
    doclayout_conf: float = 0.25
    # Caption text: prefer PDF text layer. OCR only for scanned books (slow).
    doclayout_ocr: bool = False
    # After text/OCR persist: write DocLayout IMAGE rows only (no MinerU scraps).
    doclayout_replace_mineru_images: bool = True
    # Parallel DocLayout extract: page chunk size for host YOLO service.
    doclayout_chunk_pages: int = 40
    # Commit IMAGE rows every N figures during DocLayout persist.
    doclayout_persist_batch: int = 10

    # TOPC 统一账号 API（密码校验；密钥仅后端，不直连 .66）
    topc_account_base_url: str = "http://100.64.146.58:10110"
    topc_account_api_key: str = ""
    topc_account_timeout_seconds: float = 8.0
    auth_session_hours: int = 720  # ≈ 30 days / 1 month

    # Nacos 3（4090 · namespace topc_service）
    nacos_enabled: bool = False
    nacos_server_addr: str = "192.168.110.42:8848"
    nacos_username: str = "topc"
    nacos_password: str = ""
    nacos_namespace: str = "a4c42746-e1d6-4e2d-b1ae-f1c3c6b7c9de"
    nacos_group: str = "DEFAULT_GROUP"
    nacos_service_name: str = "topc-bookgraph-api"
    nacos_ip: str = ""
    nacos_port: int = 8088

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()