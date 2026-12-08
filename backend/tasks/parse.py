"""Celery task: parse a book via MinerU (+ optional parallel DocLayout figures)."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from backend.adapters.mineru.client import MinerUError, get_mineru_client
from backend.core import minio_client
from backend.core.config import get_settings
from backend.core.database import SessionLocal
from backend.core.enums import TaskStatus
from backend.models.book import Book, FileObject
from backend.models.task import ParseTask
from backend.services.formula_enrich import enrich_book_with_formula_ocr
from backend.services.code_preserve import resolve_parse_options
from backend.services.mineru_persist import (
    persist_structured_content,
    should_force_scanned_ocr,
    store_parse_artifacts,
)
from backend.services.parse import update_task_progress
from backend.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="bookgraph.parse_book", bind=True)
def parse_book(self, parse_task_id: str) -> dict:
    task_uuid = UUID(parse_task_id)
    db = SessionLocal()
    temp_path: Path | None = None

    try:
        task = db.get(ParseTask, task_uuid)
        if task is None:
            return {"ok": False, "error": "parse task not found"}
        if task.status == TaskStatus.CANCELLED.value:
            return {"ok": False, "error": "cancelled"}

        book = db.scalar(
            select(Book)
            .options(joinedload(Book.file))
            .where(Book.id == task.book_id)
        )
        if book is None or book.deleted_at is not None:
            update_task_progress(
                db,
                task_uuid,
                status=TaskStatus.FAILED.value,
                stage="failed",
                error_message="book not found",
                log_message="book missing",
            )
            return {"ok": False, "error": "book not found"}

        file_obj: FileObject | None = book.file
        if file_obj is None:
            update_task_progress(
                db,
                task_uuid,
                status=TaskStatus.FAILED.value,
                stage="failed",
                error_message="book has no file",
                log_message="missing file object",
            )
            return {"ok": False, "error": "no file"}

        update_task_progress(
            db,
            task_uuid,
            status=TaskStatus.PARSING.value,
            stage="download",
            progress=5,
            log_message="downloading original from MinIO",
        )

        response = minio_client.get_object(file_obj.storage_path)
        try:
            raw = response.read()
        finally:
            response.close()
            response.release_conn()

        suffix = Path(file_obj.filename).suffix or ".bin"
        safe_name = Path(file_obj.filename).name or f"upload{suffix}"
        tmp_dir = Path(tempfile.mkdtemp(prefix="bookgraph_parse_"))
        temp_path = tmp_dir / safe_name
        temp_path.write_bytes(raw)

        update_task_progress(
            db,
            task_uuid,
            stage="submit",
            progress=15,
            log_message="submitting to MinerU",
        )

        client = get_mineru_client()
        if not client.health():
            raise MinerUError("MinerU service unavailable; start with: docker compose --profile mineru up -d")

        available_tiers = client.list_tiers()
        options = resolve_parse_options(
            dict(task.params or {}),
            available_tiers=available_tiers or None,
        )
        options.setdefault("sha256sum", file_obj.sha256)
        if available_tiers:
            options["available_tiers"] = available_tiers
        # Persist resolved knobs back onto the task for observability.
        task.params = {**(task.params or {}), **{
            k: options[k]
            for k in ("parse_mode", "tier", "ocr_mode", "promote_fenced_code", "promote_code_like_paragraphs")
            if k in options
        }}
        db.add(task)
        db.commit()

        # DocLayout runs as a sibling Celery task (enqueue_parse_for_book /
        # start_parse). MinerU here only owns text/structure.
        settings = get_settings()

        result = client.parse(temp_path, options=options)

        update_task_progress(
            db,
            task_uuid,
            stage="store",
            progress=70,
            engine_version=result.engine_version,
            params_patch={
                "mineru_task_id": result.mineru_task_id,
                "mineru_file_id": result.file_id,
                "mineru_tier": result.tier,
                "parse_mode": options.get("parse_mode") or "default",
            },
            log_message=(
                f"MinerU completed task={result.mineru_task_id} "
                f"mode={options.get('parse_mode') or 'default'} tier={result.tier}"
            ),
        )

        skip_mineru_images = bool(
            settings.doclayout_enabled and settings.doclayout_replace_mineru_images
        )
        artifact_keys = store_parse_artifacts(
            book_id=book.id,
            parse_task_id=task_uuid,
            zip_bytes=result.zip_bytes,
            skip_images=skip_mineru_images,
        )

        update_task_progress(
            db,
            task_uuid,
            stage="persist",
            progress=85,
            params_patch={"artifact_keys": artifact_keys},
            log_message=(
                "stored parse artifacts to MinIO"
                + (" (MinerU images stripped; DocLayout owns figures)" if skip_mineru_images else "")
            ),
        )

        stats = persist_structured_content(
            db,
            book_id=book.id,
            zip_bytes=result.zip_bytes,
            parse_options=options,
            artifact_keys=artifact_keys,
            parse_task_id=task_uuid,
            skip_mineru_images=skip_mineru_images,
        )

        # Scanned PDFs may keep a spam/ads text layer while real content is page images.
        force_ocr = should_force_scanned_ocr(stats, pdf_bytes_len=len(raw))
        # code_preserve already lifted CODE blocks; formula OCR rewrite would wipe them.
        skip_enrich_for_code = (
            (options.get("parse_mode") == "code_preserve" or bool(options.get("promote_fenced_code")))
            and int(stats.get("code_blocks") or 0) > 0
            and not force_ocr
        )

        if skip_enrich_for_code:
            update_task_progress(
                db,
                task_uuid,
                stage="formula_enrich",
                progress=92,
                params_patch={"persist_stats": stats, "formula_enrich_skipped": "code_preserve"},
                log_message=(
                    f"skip formula enrich to preserve {stats.get('code_blocks')} CODE blocks "
                    f"(parse_mode=code_preserve)"
                ),
            )
            stats = {
                **stats,
                "formula_enrich": {
                    "ok": False,
                    "skipped": True,
                    "reason": "code_preserve_keep_code_blocks",
                },
            }
            log_msg = (
                f"persisted chapters={stats.get('chapters')} blocks={stats.get('blocks')} "
                f"code_blocks={stats.get('code_blocks')}; formula enrich skipped"
            )
        else:
            update_task_progress(
                db,
                task_uuid,
                stage="formula_enrich",
                progress=92,
                params_patch={"persist_stats": stats},
                log_message=(
                    "MinerU persisted; "
                    + (
                        "scanned/image-heavy result → DeepSeek OCR"
                        if force_ocr
                        else "enriching formulas via DeepSeek OCR"
                    )
                ),
            )
            try:
                enrich_stats = enrich_book_with_formula_ocr(
                    db,
                    book_id=book.id,
                    parse_task_id=task_uuid,
                    filename=safe_name,
                    pdf_bytes=raw,
                    force=force_ocr,
                )
            except Exception as enrich_exc:  # noqa: BLE001
                # Do not fail the whole parse on OCR/enrich bugs; MinerU text may still be usable.
                enrich_stats = {
                    "ok": False,
                    "error": f"{type(enrich_exc).__name__}: {enrich_exc}"[:1000],
                }
            if enrich_stats.get("ok"):
                stats = {**stats, "formula_enrich": enrich_stats}
                log_msg = (
                    f"persisted OCR chapters={enrich_stats.get('chapters')} "
                    f"blocks={enrich_stats.get('blocks')} (formulas enriched)"
                )
            else:
                stats = {**stats, "formula_enrich": enrich_stats}
                log_msg = (
                    f"persisted chapters={stats.get('chapters')} blocks={stats.get('blocks')}; "
                    f"formula enrich skipped/failed: {enrich_stats.get('reason') or enrich_stats.get('error') or enrich_stats}"
                )
                # Image-only MinerU output with failed OCR → treat as parse failure.
                if force_ocr and int(stats.get("text_blocks") or 0) <= 0:
                    raise RuntimeError(
                        f"scanned/image-heavy parse needs OCR, but enrich failed: "
                        f"{enrich_stats.get('reason') or enrich_stats.get('error') or enrich_stats}"
                    )

        # Caption enrich for DocLayout images already persisted by the sibling task.
        if settings.doclayout_enabled and settings.doclayout_replace_mineru_images:
            try:
                from backend.services.doclayout_captions import (
                    enrich_doclayout_figure_names_from_parse,
                )

                cap_stats = enrich_doclayout_figure_names_from_parse(db, book.id)
                stats = {
                    **stats,
                    "doclayout": {
                        "parallel_task": True,
                        "caption_enrich": cap_stats,
                    },
                }
                if cap_stats.get("updated"):
                    log_msg = (
                        f"{log_msg}; doclayout caption_enrich={cap_stats.get('updated')}"
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("doclayout caption enrich after parse failed: %s", exc)

        update_task_progress(
            db,
            task_uuid,
            status=TaskStatus.COMPLETED.value,
            stage="done",
            progress=100,
            params_patch={"persist_stats": stats},
            log_message=log_msg[:2000],
        )
        # Align book parse_status via COMPLETED handler in update_task_progress
        # Also set PARSED explicitly for task status visibility in UI that checks PARSED
        task = db.get(ParseTask, task_uuid)
        auto_extract = None
        auto_embed = None
        vision_queued = None
        if task is not None and task.status == TaskStatus.COMPLETED.value:
            # keep COMPLETED as terminal for parse_tasks; books already PARSED
            try:
                from backend.services.auto_pipeline import maybe_auto_extract_after_parse

                auto_extract = maybe_auto_extract_after_parse(db, task.book_id)
            except Exception:
                auto_extract = None
            # Text embeddings: dedicated ``embed`` queue — parallel with extract/vision.
            try:
                from backend.services.auto_pipeline import maybe_auto_embed_after_parse

                auto_embed = maybe_auto_embed_after_parse(task.book_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("embed auto-enqueue failed: %s", exc)
                auto_embed = None
            # Qwen vision: dedicated Celery queue ``vision`` (Redis broker + Redis VLM cache).
            try:
                from backend.services.vision_queue import maybe_enqueue_vision_after_parse

                vision_queued = maybe_enqueue_vision_after_parse(task.book_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("vision auto-enqueue failed: %s", exc)
                vision_queued = None

        return {
            "ok": True,
            "parse_task_id": parse_task_id,
            "mineru_task_id": result.mineru_task_id,
            "stats": stats,
            "artifacts": artifact_keys,
            "auto_extract_task": auto_extract,
            "auto_embed": auto_embed,
            "vision_queued": vision_queued,
        }
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        try:
            update_task_progress(
                db,
                task_uuid,
                status=TaskStatus.FAILED.value,
                stage="failed",
                error_message=str(exc)[:4000],
                log_message=f"parse failed: {exc}",
            )
        except Exception:
            pass
        return {"ok": False, "error": str(exc)}
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
                temp_path.parent.rmdir()
            except Exception:
                pass
        db.close()
