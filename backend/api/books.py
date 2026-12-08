"""Books upload and management API."""

from __future__ import annotations

from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session

from backend.core import minio_client
from backend.core.async_work import run_in_thread
from backend.core.database import SessionLocal, get_db
from backend.core.response import fail, ok
from backend.schemas.books import BatchTaskItem, BatchTaskOut, BookUpdate
from backend.schemas.tasks import ParseRequest
from backend.schemas.toc_guide import TocAnalyzeRequest, TocDraftUpdate
from backend.schemas.vision import VisionAnnotateBlockIn, VisionAnnotateBookIn
from backend.services.auto_pipeline import maybe_auto_parse_after_upload
from backend.services.books import (
    BookCreateInput,
    BookNotFoundError,
    DuplicateBookFileError,
    create_book_from_upload,
    delete_book,
    get_book,
    list_books,
    list_books_needing_extract,
    list_books_needing_parse,
    update_book,
)
from backend.adapters.docling_graph.client import get_docling_graph_client
from backend.services.document import (
    DocumentNotFoundError,
    build_unified_document,
    get_block,
    list_blocks,
)
from backend.services.chapter_gate import (
    is_chapter_split_confirmed as _is_chapter_confirmed,
)
from backend.services.images_gate import (
    is_images_extract_confirmed as _is_images_confirmed,
)
from backend.services.extract import ExtractNotReadyError, create_extract_task
from backend.services.summarize_pipeline import summarize_book_full
from backend.services.graph_query import (
    get_book_graph,
    list_book_entities,
    list_book_relations,
)
from backend.services.parse import (
    ChapterSplitUnconfirmedError,
    ParseConflictError,
    ParseNotFoundError,
    bind_celery_task,
    create_parse_task,
    get_active_book,
    task_to_dict,
)
from backend.services.storage import StorageValidationError
from backend.tasks.embeddings import index_embeddings as index_embeddings_task
from backend.tasks.extract import extract_graph as extract_graph_task
from backend.tasks.parse import parse_book as parse_book_task
from backend.services.embedding_client import embedding_health

router = APIRouter(prefix="/books", tags=["books"])


def _chapter_confirm_guard(book, action: str) -> JSONResponse | None:
    if _is_chapter_confirmed(book):
        return None
    return JSONResponse(
        status_code=409,
        content=fail(
            f"章节划分尚未人工确认，暂不允许{action}。请先确认章节并点击同意。",
            code=409,
            data={
                "reason": "chapter_split_unconfirmed",
                "book_id": str(getattr(book, "id", "")),
            },
        ),
    )


def _images_confirm_guard(book, action: str) -> JSONResponse | None:
    if _is_images_confirmed(book):
        return None
    return JSONResponse(
        status_code=409,
        content=fail(
            f"抽图结果尚未人工确认，暂不允许{action}。请先确认配图后再继续。",
            code=409,
            data={
                "reason": "images_extract_unconfirmed",
                "book_id": str(getattr(book, "id", "")),
            },
        ),
    )


def _create_book_sync(
    *,
    title: str,
    author: str | None,
    category: str | None,
    description: str | None,
    force_create: bool,
    chapter_split_mode: str,
    filename: str,
    content_type: str | None,
    data: bytes,
):
    """Blocking upload path — always runs on the API thread pool."""
    db = SessionLocal()
    try:
        book = create_book_from_upload(
            db,
            meta=BookCreateInput(
                title=title,
                author=author,
                category=category,
                description=description,
                force_create=force_create,
                chapter_split_mode=chapter_split_mode,
            ),
            filename=filename,
            content_type=content_type,
            data=data,
        )
        payload = book.model_dump(mode="json")
        try:
            auto_parse = maybe_auto_parse_after_upload(db, book.id)
            if auto_parse is not None:
                payload["auto_parse_task"] = auto_parse
                if not auto_parse.get("skipped"):
                    payload["parse_status"] = "PARSING"
        except Exception:
            # Upload already succeeded; auto-parse is best-effort.
            pass
        return ok(payload)
    except DuplicateBookFileError as exc:
        return JSONResponse(
            status_code=409,
            content=fail(
                "检测到相同文件已存在，如需创建新书籍记录请设置 force_create=true",
                code=409,
                data=exc.payload.model_dump(mode="json"),
            ),
        )
    except StorageValidationError as exc:
        return JSONResponse(status_code=400, content=fail(str(exc), code=400))
    finally:
        db.close()


@router.post("")
async def create_book(
    title: str = Form(..., description="书名"),
    author: str | None = Form(None, description="作者"),
    category: str | None = Form(None, description="分类"),
    description: str | None = Form(None, description="简介"),
    force_create: bool = Form(
        False, description="内容重复（sha256 命中）时是否仍然创建"
    ),
    chapter_split_mode: str = Form(
        ...,
        description="划章方式：heading（按标题层级）或 toc_guided（目录引导）",
    ),
    file: UploadFile = File(..., description="书籍文件（PDF/EPUB）"),
):
    mode = (chapter_split_mode or "").strip().lower()
    if mode not in {"heading", "toc_guided"}:
        return JSONResponse(
            status_code=400,
            content=fail("chapter_split_mode 必须是 heading 或 toc_guided", code=400),
        )
    # Keep the event loop free: only await the upload body, then hand DB/MinIO
    # work to the shared thread pool (Session is created inside the worker).
    raw = await file.read()
    return await run_in_thread(
        _create_book_sync,
        title=title,
        author=author,
        category=category,
        description=description,
        force_create=force_create,
        chapter_split_mode=mode,
        filename=file.filename or "upload.bin",
        content_type=file.content_type,
        data=raw,
    )

@router.get("")
def get_books(
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(20, ge=1, le=100, description="每页条数"),
    q: str | None = Query(None, description="按书名/作者/简介模糊搜索"),
    category: str | None = Query(None, description="按分类过滤"),
    db: Session = Depends(get_db),
):
    result = list_books(db, page=page, page_size=page_size, q=q, category=category)
    return ok(result.model_dump(mode="json"))


@router.get("/categories")
def get_book_categories():
    """Canonical category labels for upload / filter dropdowns."""
    from backend.services.book_categories import BOOK_CATEGORIES

    return ok({"items": list(BOOK_CATEGORIES)})


@router.post("/batch-parse")
def batch_parse(db: Session = Depends(get_db)):
    """Queue parse for all books that are PENDING/FAILED (never completed)."""
    candidates = list_books_needing_parse(db)
    started: list[BatchTaskItem] = []
    skipped: list[BatchTaskItem] = []
    for book in candidates:
        if not _is_chapter_confirmed(book):
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    reason="章节划分未人工确认",
                )
            )
            continue
        try:
            task = create_parse_task(db, book, params={})
            async_result = parse_book_task.delay(str(task.id))
            task = bind_celery_task(db, task.id, async_result.id)
            try:
                from backend.services.auto_pipeline import enqueue_doclayout_for_book

                enqueue_doclayout_for_book(book.id, task.id)
            except Exception:
                pass
            started.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    task_id=task.id,
                    status=task.status,
                )
            )
        except ParseConflictError as exc:
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    task_id=exc.task.id,
                    status=exc.task.status,
                    reason="已有进行中的解析任务",
                )
            )
        except Exception as exc:  # noqa: BLE001
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    reason=str(exc) or "发起失败",
                )
            )
    result = BatchTaskOut(
        action="parse",
        started=started,
        skipped=skipped,
        started_count=len(started),
        skipped_count=len(skipped),
        candidate_count=len(candidates),
    )
    return ok(result.model_dump(mode="json"))


@router.post("/batch-extract")
def batch_extract(db: Session = Depends(get_db)):
    """Queue knowledge extract for parsed books that never completed extraction."""
    if not get_docling_graph_client().health():
        return JSONResponse(
            status_code=503,
            content=fail(
                "知识抽取未配置：请设置 DEEPSEEK_API_KEY 与 DOCLING_GRAPH_PROVIDER/MODEL",
                code=503,
            ),
        )
    candidates = list_books_needing_extract(db)
    started: list[BatchTaskItem] = []
    skipped: list[BatchTaskItem] = []
    for book in candidates:
        if not _is_chapter_confirmed(book):
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    reason="章节划分未人工确认",
                )
            )
            continue
        try:
            task = create_extract_task(db, book)
            async_result = extract_graph_task.delay(str(task.id))
            task = bind_celery_task(db, task.id, async_result.id)
            started.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    task_id=task.id,
                    status=task.status,
                )
            )
        except ParseConflictError as exc:
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    task_id=exc.task.id,
                    status=exc.task.status,
                    reason="已有进行中的知识抽取任务",
                )
            )
        except ExtractNotReadyError as exc:
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    reason=exc.message,
                )
            )
        except Exception as exc:  # noqa: BLE001
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    reason=str(exc) or "发起失败",
                )
            )
    result = BatchTaskOut(
        action="extract",
        started=started,
        skipped=skipped,
        started_count=len(started),
        skipped_count=len(skipped),
        candidate_count=len(candidates),
    )
    return ok(result.model_dump(mode="json"))


@router.post("/batch-restructure")
def batch_restructure(
    force: bool = Query(True),
    reindex: bool = Query(False),
    only_missing: bool = Query(True),
    db: Session = Depends(get_db),
):
    """
    Queue parallel knowledge restructure for COMPLETED books:
    rebuild chapters → section/entity/chapter summarize → book overview.
    """
    from datetime import datetime, timezone

    from backend.core.enums import GraphStatus
    from backend.models.book import Book
    from backend.tasks.restructure import restructure_book_task
    from sqlalchemy import select

    candidates = list(
        db.scalars(
            select(Book).where(
                Book.deleted_at.is_(None),
                Book.graph_status == GraphStatus.COMPLETED.value,
            )
        ).all()
    )
    started: list[BatchTaskItem] = []
    skipped: list[BatchTaskItem] = []
    for book in candidates:
        if not _is_chapter_confirmed(book):
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    status="idle",
                    reason="章节划分未人工确认",
                )
            )
            continue
        meta = dict(book.knowledge_meta or {})
        rest = meta.get("restructure") if isinstance(meta.get("restructure"), dict) else {}
        if only_missing and rest.get("status") == "done" and (book.overview_summary or "").strip():
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    status="done",
                    reason="已完成体系重构",
                )
            )
            continue
        if rest.get("status") == "running":
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    status="running",
                    reason=rest.get("celery_task_id") or "进行中",
                )
            )
            continue
        try:
            meta["restructure"] = {
                "status": "queued",
                "stage": "queued",
                "progress": 0,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            book.knowledge_meta = meta
            db.add(book)
            db.commit()
            async_result = restructure_book_task.delay(str(book.id), force, reindex)
            meta = dict(book.knowledge_meta or {})
            meta["restructure"] = {
                **(meta.get("restructure") or {}),
                "status": "queued",
                "celery_task_id": async_result.id,
            }
            book.knowledge_meta = meta
            db.add(book)
            db.commit()
            started.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    task_id=async_result.id,
                    status="queued",
                    reason=async_result.id,
                )
            )
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    reason=str(exc) or "发起失败",
                )
            )
    result = BatchTaskOut(
        action="restructure",
        started=started,
        skipped=skipped,
        started_count=len(started),
        skipped_count=len(skipped),
        candidate_count=len(candidates),
    )
    return ok(result.model_dump(mode="json"))


@router.get("/restructure-status")
def restructure_status(db: Session = Depends(get_db)):
    """Aggregate knowledge restructure progress for frontend visualization."""
    from backend.core.enums import GraphStatus
    from backend.models.book import Book
    from sqlalchemy import select

    books = list(
        db.scalars(
            select(Book).where(
                Book.deleted_at.is_(None),
                Book.graph_status == GraphStatus.COMPLETED.value,
            )
        ).all()
    )
    items = []
    counts = {"queued": 0, "running": 0, "done": 0, "failed": 0, "idle": 0}
    for b in books:
        rest = (b.knowledge_meta or {}).get("restructure") or {}
        status = rest.get("status") or "idle"
        if status not in counts:
            status = "idle"
        counts[status] = counts.get(status, 0) + 1
        overview = (b.knowledge_meta or {}).get("overview") or {}
        items.append(
            {
                "book_id": str(b.id),
                "title": b.title,
                "status": status,
                "stage": rest.get("stage"),
                "progress": int(rest.get("progress") or 0),
                "error": rest.get("error"),
                "celery_task_id": rest.get("celery_task_id"),
                "updated_at": rest.get("updated_at"),
                "has_overview": bool((b.overview_summary or "").strip()),
                "overview_summary": (overview.get("summary") or b.overview_summary or None),
                "content_scope": overview.get("content_scope"),
                "goals": overview.get("goals"),
            }
        )
    total = len(books) or 1
    done = counts.get("done", 0)
    return ok(
        {
            "counts": counts,
            "total": len(books),
            "done": done,
            "percent": round(100.0 * done / total, 1),
            "items": items,
        }
    )


@router.get("/{book_id}")
def get_book_detail(book_id: UUID, db: Session = Depends(get_db)):
    try:
        book = get_book(db, book_id)
        return ok(book.model_dump(mode="json"))
    except BookNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))


@router.patch("/{book_id}")
def patch_book(book_id: UUID, payload: BookUpdate, db: Session = Depends(get_db)):
    try:
        book = update_book(db, book_id, payload)
        return ok(book.model_dump(mode="json"))
    except BookNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except StorageValidationError as exc:
        return JSONResponse(status_code=400, content=fail(str(exc), code=400))


@router.delete("/{book_id}")
def remove_book(book_id: UUID, db: Session = Depends(get_db)):
    try:
        delete_book(db, book_id)
        return ok({"deleted": True})
    except BookNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))


@router.post("/{book_id}/parse")
def start_parse(
    book_id: UUID,
    payload: ParseRequest | None = None,
    db: Session = Depends(get_db),
):
    payload = payload or ParseRequest()
    try:
        book = get_active_book(db, book_id)
        blocked = _chapter_confirm_guard(book, "解析")
        if blocked is not None:
            return blocked
        if book.file_id is None:
            return JSONResponse(status_code=400, content=fail("书籍没有关联文件", code=400))

        params: dict = {}
        if payload.page_range:
            params["page_range"] = payload.page_range
        if payload.tier:
            params["tier"] = payload.tier
        if payload.ocr_mode:
            params["ocr_mode"] = payload.ocr_mode
        if payload.parse_mode:
            params["parse_mode"] = payload.parse_mode

        task = create_parse_task(db, book, params=params)
        async_result = parse_book_task.delay(str(task.id))
        task = bind_celery_task(db, task.id, async_result.id)
        out = task_to_dict(task, include_logs=False)
        try:
            from backend.services.auto_pipeline import enqueue_doclayout_for_book

            out["doclayout_task"] = enqueue_doclayout_for_book(book.id, task.id)
        except Exception as exc:  # noqa: BLE001
            out["doclayout_task"] = {"ok": False, "error": str(exc)[:200]}
        return ok(out)
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except ParseConflictError as exc:
        return JSONResponse(
            status_code=409,
            content=fail(
                "该书已有进行中的解析任务",
                code=409,
                data=task_to_dict(exc.task, include_logs=False),
            ),
        )
    except ChapterSplitUnconfirmedError as exc:
        return JSONResponse(status_code=409, content=fail(str(exc), code=409))


@router.post("/{book_id}/extract-graph")
def start_extract_graph(book_id: UUID, db: Session = Depends(get_db)):
    try:
        if not get_docling_graph_client().health():
            return JSONResponse(
                status_code=503,
                content=fail(
                    "知识抽取未配置：请设置 DEEPSEEK_API_KEY 与 DOCLING_GRAPH_PROVIDER/MODEL",
                    code=503,
                ),
            )
        book = get_active_book(db, book_id)
        blocked = _chapter_confirm_guard(book, "知识抽取")
        if blocked is not None:
            return blocked
        task = create_extract_task(db, book)
        async_result = extract_graph_task.delay(str(task.id))
        task = bind_celery_task(db, task.id, async_result.id)
        return ok(task_to_dict(task, include_logs=False))
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except ExtractNotReadyError as exc:
        return JSONResponse(status_code=400, content=fail(exc.message, code=400))
    except ChapterSplitUnconfirmedError as exc:
        return JSONResponse(status_code=409, content=fail(str(exc), code=409))
    except ParseConflictError as exc:
        return JSONResponse(
            status_code=409,
            content=fail(
                "该书已有进行中的知识抽取任务",
                code=409,
                data=task_to_dict(exc.task, include_logs=False),
            ),
        )


@router.post("/{book_id}/extract-relations")
def start_extract_relations(book_id: UUID, db: Session = Depends(get_db)):
    """Re-run relation extract only, keeping existing entities."""
    try:
        if not get_docling_graph_client().health():
            return JSONResponse(
                status_code=503,
                content=fail(
                    "知识抽取未配置：请设置 DEEPSEEK_API_KEY 与 DOCLING_GRAPH_PROVIDER/MODEL",
                    code=503,
                ),
            )
        book = get_active_book(db, book_id)
        blocked = _chapter_confirm_guard(book, "关系抽取")
        if blocked is not None:
            return blocked
        from sqlalchemy import select as sa_select
        from backend.models.graph import EntityBook

        has_entities = db.scalar(
            sa_select(EntityBook.entity_id).where(EntityBook.book_id == book_id).limit(1)
        )
        if has_entities is None:
            return JSONResponse(
                status_code=400,
                content=fail("该书尚无实体，请先完整抽取图谱", code=400),
            )
        task = create_extract_task(
            db, book, params={"mode": "relations_only", "triggered_by": "extract_relations"}
        )
        async_result = extract_graph_task.delay(str(task.id))
        task = bind_celery_task(db, task.id, async_result.id)
        return ok(task_to_dict(task, include_logs=False))
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except ExtractNotReadyError as exc:
        return JSONResponse(status_code=400, content=fail(exc.message, code=400))
    except ChapterSplitUnconfirmedError as exc:
        return JSONResponse(status_code=409, content=fail(str(exc), code=409))
    except ParseConflictError as exc:
        return JSONResponse(
            status_code=409,
            content=fail(
                "该书已有进行中的知识抽取任务",
                code=409,
                data=task_to_dict(exc.task, include_logs=False),
            ),
        )


@router.post("/{book_id}/rebuild-chapters")
def rebuild_chapters(book_id: UUID, db: Session = Depends(get_db)):
    """Rebuild chapter tree from blocks (promote markdown/EPUB headings)."""
    try:
        book = get_active_book(db, book_id)
        blocked = _chapter_confirm_guard(book, "重建章节")
        if blocked is not None:
            return blocked
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    try:
        from backend.services.mineru_persist import rebuild_chapters_from_blocks

        stats = rebuild_chapters_from_blocks(db, book_id)
        return ok(stats)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return JSONResponse(
            status_code=500,
            content=fail(f"重建目录失败: {exc}", code=500),
        )


@router.post("/{book_id}/summarize")
@router.post("/{book_id}/summarize-chapters")
def summarize_chapters(
    book_id: UUID,
    sections: bool = Query(True),
    entities: bool = Query(True),
    chapters: bool = Query(True),
    force: bool = Query(False),
    reindex: bool = Query(False),
    async_mode: bool = Query(False, alias="async"),
    db: Session = Depends(get_db),
):
    """Generate/refresh section, entity-text, and chapter summaries."""
    try:
        book = get_active_book(db, book_id)
        blocked = _chapter_confirm_guard(book, "摘要")
        if blocked is not None:
            return blocked
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))

    if async_mode:
        from backend.tasks.summarize import summarize_book_task

        async_result = summarize_book_task.delay(
            str(book_id),
            sections,
            entities,
            chapters,
            force,
            reindex,
            False,
        )
        return ok(
            {
                "book_id": str(book_id),
                "celery_task_id": async_result.id,
                "status": "queued",
                "sections": sections,
                "entities": entities,
                "chapters": chapters,
                "force": force,
                "reindex": reindex,
            }
        )

    try:
        stats = summarize_book_full(
            db,
            book_id=book_id,
            sections=sections,
            entities=entities,
            chapters=chapters,
            force=force,
        )
        db.commit()
        embed_info = None
        if reindex:
            from backend.tasks.embeddings import index_embeddings as index_embeddings_task

            async_result = index_embeddings_task.delay(str(book_id), False)
            embed_info = {"celery_task_id": async_result.id, "queued": True}
        return ok({**stats, "reindex": embed_info})
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return JSONResponse(
            status_code=500,
            content=fail(f"摘要失败: {exc}", code=500),
        )


@router.post("/{book_id}/restructure")
def restructure_one(
    book_id: UUID,
    force: bool = Query(True),
    reindex: bool = Query(False),
    async_mode: bool = Query(True, alias="async"),
    db: Session = Depends(get_db),
):
    try:
        book = get_active_book(db, book_id)
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    blocked = _chapter_confirm_guard(book, "体系重构")
    if blocked is not None:
        return blocked

    if async_mode:
        from backend.tasks.restructure import restructure_book_task

        meta = dict(book.knowledge_meta or {})
        meta["restructure"] = {
            "status": "queued",
            "stage": "queued",
            "progress": 0,
        }
        book.knowledge_meta = meta
        db.add(book)
        db.commit()
        async_result = restructure_book_task.delay(str(book_id), force, reindex)
        meta["restructure"]["celery_task_id"] = async_result.id
        book.knowledge_meta = meta
        db.add(book)
        db.commit()
        return ok(
            {
                "book_id": str(book_id),
                "celery_task_id": async_result.id,
                "status": "queued",
            }
        )

    from backend.services.restructure import restructure_book

    result = restructure_book(db, book_id=book_id, force=force, reindex=reindex)
    if not result.get("ok"):
        return JSONResponse(status_code=500, content=fail(result.get("error") or "重构失败", code=500))
    return ok(result)


@router.post("/batch-summarize")
def batch_summarize(
    sections: bool = Query(True),
    entities: bool = Query(True),
    chapters: bool = Query(True),
    force: bool = Query(False),
    reindex: bool = Query(True),
    db: Session = Depends(get_db),
):
    """Queue summarization for books with completed graph extraction."""
    from backend.core.enums import GraphStatus
    from backend.models.book import Book
    from backend.tasks.summarize import summarize_book_task
    from sqlalchemy import select

    candidates = list(
        db.scalars(
            select(Book).where(
                Book.deleted_at.is_(None),
                Book.graph_status == GraphStatus.COMPLETED.value,
            )
        ).all()
    )
    started: list[BatchTaskItem] = []
    skipped: list[BatchTaskItem] = []
    for book in candidates:
        if not _is_chapter_confirmed(book):
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    reason="章节划分未人工确认",
                )
            )
            continue
        try:
            async_result = summarize_book_task.delay(
                str(book.id),
                sections,
                entities,
                chapters,
                force,
                reindex,
                False,
            )
            started.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    task_id=None,
                    status="queued",
                    reason=async_result.id,
                )
            )
        except Exception as exc:  # noqa: BLE001
            skipped.append(
                BatchTaskItem(
                    book_id=book.id,
                    title=book.title,
                    reason=str(exc) or "发起失败",
                )
            )
    result = BatchTaskOut(
        action="summarize",
        started=started,
        skipped=skipped,
        started_count=len(started),
        skipped_count=len(skipped),
        candidate_count=len(candidates),
    )
    return ok(result.model_dump(mode="json"))


@router.post("/{book_id}/index-embeddings")
def start_index_embeddings(
    book_id: UUID,
    include_blocks: bool = Query(True, description="是否同时索引正文块（否则只索引实体/摘要）"),
    db: Session = Depends(get_db),
):
    """Rebuild vector/tsvector index chunks for a book (Celery async)."""
    try:
        book = get_active_book(db, book_id)
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    blocked = _chapter_confirm_guard(book, "向量索引")
    if blocked is not None:
        return blocked
    if not embedding_health():
        return JSONResponse(
            status_code=503,
            content=fail(
                "Embedding 服务不可用：请在 4090 主机启动 TEI（BGE-M3），并设置 EMBEDDING_BASE_URL",
                code=503,
            ),
        )
    async_result = index_embeddings_task.delay(str(book_id), include_blocks)
    return ok(
        {
            "book_id": str(book_id),
            "celery_task_id": async_result.id,
            "include_blocks": include_blocks,
            "status": "queued",
        }
    )


@router.get("/{book_id}/entities")
def get_book_entities(book_id: UUID, db: Session = Depends(get_db)):
    try:
        result = list_book_entities(db, book_id)
        return ok(result.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))


@router.get("/{book_id}/relations")
def get_book_relations(book_id: UUID, db: Session = Depends(get_db)):
    try:
        result = list_book_relations(db, book_id)
        return ok(result.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))


@router.get("/{book_id}/graph")
def get_book_knowledge_graph(
    book_id: UUID,
    q: str | None = Query(None, description="按实体名/别名过滤"),
    entity_types: str | None = Query(None, description="实体类型过滤，逗号分隔，如 Concept,Algorithm"),
    relation_types: str | None = Query(None, description="关系类型过滤，逗号分隔"),
    db: Session = Depends(get_db),
):
    try:
        result = get_book_graph(
            db,
            book_id,
            q=q,
            entity_types=entity_types,
            relation_types=relation_types,
        )
        return ok(result.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))


@router.get("/{book_id}/document")
def get_book_document(
    book_id: UUID,
    include_blocks: bool = Query(
        False,
        description="是否内嵌全部正文块；大书请保持 false，再按章节分页拉 /blocks",
    ),
    db: Session = Depends(get_db),
):
    try:
        doc = build_unified_document(db, book_id, include_blocks=include_blocks)
        return ok(doc.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))


@router.get("/{book_id}/blocks")
def get_book_blocks(
    book_id: UUID,
    chapter_id: UUID | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    try:
        result = list_blocks(
            db,
            book_id,
            chapter_id=chapter_id,
            limit=limit,
            offset=offset,
        )
        return ok(result.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))


@router.get("/{book_id}/blocks/{block_id}")
def get_book_block(
    book_id: UUID,
    block_id: UUID,
    db: Session = Depends(get_db),
):
    try:
        block = get_block(db, book_id, block_id)
        return ok(block.model_dump(mode="json"))
    except DocumentNotFoundError as exc:
        msg = "正文块不存在" if "block" in str(exc) else "书籍不存在"
        return JSONResponse(status_code=404, content=fail(msg, code=404))


@router.get("/{book_id}/toc")
def get_book_toc_draft(book_id: UUID, db: Session = Depends(get_db)):
    """Return saved TOC-guide draft from knowledge_meta."""
    from backend.services.toc_guide import get_toc_draft

    try:
        book = get_active_book(db, book_id)
    except (DocumentNotFoundError, ParseNotFoundError):
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    return ok(get_toc_draft(book).model_dump(mode="json"))


@router.post("/{book_id}/toc/analyze")
def analyze_book_toc(
    book_id: UUID,
    payload: TocAnalyzeRequest,
    db: Session = Depends(get_db),
):
    """OCR + structure TOC pages into editable chapter entries."""
    from backend.services.toc_guide import TocGuideError, analyze_toc

    try:
        draft = analyze_toc(db, book_id, payload.toc_pdf_pages)
        return ok(draft.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except TocGuideError as exc:
        return JSONResponse(status_code=400, content=fail(str(exc), code=400))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(f"目录分析失败: {exc}", code=500))


@router.post("/{book_id}/toc/calibrate")
def calibrate_book_toc(book_id: UUID, db: Session = Depends(get_db)):
    """Match TOC titles in body blocks and compute PDF page offset."""
    from backend.services.toc_guide import TocGuideError, calibrate_toc

    try:
        draft = calibrate_toc(db, book_id)
        return ok(draft.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except TocGuideError as exc:
        return JSONResponse(status_code=400, content=fail(str(exc), code=400))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(f"偏移测算失败: {exc}", code=500))


@router.put("/{book_id}/toc/draft")
def put_book_toc_draft(
    book_id: UUID,
    payload: TocDraftUpdate,
    db: Session = Depends(get_db),
):
    """Save user-edited TOC draft before apply."""
    from backend.services.toc_guide import TocGuideError, update_toc_draft

    try:
        draft = update_toc_draft(db, book_id, payload)
        return ok(draft.model_dump(mode="json"))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except TocGuideError as exc:
        return JSONResponse(status_code=400, content=fail(str(exc), code=400))


@router.post("/{book_id}/toc/apply")
def apply_book_toc(
    book_id: UUID,
    parse_profile: str = Query("code", description="code|normal"),
    db: Session = Depends(get_db),
):
    """Rebuild chapters from confirmed TOC ranges; hang blocks if present; else queue parse."""
    from datetime import datetime, timezone
    from backend.services.auto_pipeline import enqueue_parse_for_book
    from backend.services.toc_guide import TocGuideError, apply_toc

    try:
        result = apply_toc(db, book_id)
        payload = result.model_dump(mode="json")
        book = get_active_book(db, book_id)
        meta = dict(book.knowledge_meta or {})
        meta["chapter_split_confirmed"] = True
        meta["chapter_split_confirmed_at"] = datetime.now(timezone.utc).isoformat()
        book.knowledge_meta = meta
        db.add(book)
        db.commit()
        profile = (parse_profile or "code").strip().lower()
        parse_params = {"triggered_by": "after_toc_apply_confirm"}
        if profile == "normal":
            parse_params.update({"parse_mode": "default", "tier": "flash", "ocr_mode": "txt"})
        else:
            # Default to code-preserve profile
            parse_params.update({"parse_mode": "code_preserve"})
        try:
            parse_task = enqueue_parse_for_book(
                db,
                book,
                params=parse_params,
            )
            payload["parse_queued"] = parse_task is not None
            payload["parse_task"] = parse_task
            payload["parse_profile"] = profile
            payload["summarize_queued"] = False
        except Exception as queue_exc:  # noqa: BLE001
            payload["parse_queued"] = False
            payload["parse_error"] = str(queue_exc)[:300]
            payload["summarize_queued"] = False
        return ok(payload)
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except TocGuideError as exc:
        return JSONResponse(status_code=400, content=fail(str(exc), code=400))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(f"划章应用失败: {exc}", code=500))


@router.post("/{book_id}/chapters/confirm")
def confirm_book_chapter_split(book_id: UUID, db: Session = Depends(get_db)):
    """Manual gate: user confirms chapter split is correct."""
    from datetime import datetime, timezone

    try:
        book = get_active_book(db, book_id)
        meta = dict(book.knowledge_meta or {})
        meta["chapter_split_confirmed"] = True
        meta["chapter_split_confirmed_at"] = datetime.now(timezone.utc).isoformat()
        book.knowledge_meta = meta
        db.add(book)
        db.commit()
        return ok(
            {
                "book_id": str(book_id),
                "chapter_split_confirmed": True,
                "chapter_split_confirmed_at": meta["chapter_split_confirmed_at"],
            }
        )
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))


@router.get("/{book_id}/images")
def list_book_figure_images(
    book_id: UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    chapter_id: UUID | None = Query(None, description="Filter figures to one chapter"),
    db: Session = Depends(get_db),
):
    """List IMAGE blocks bound to a book, each with an ``image_url`` access path."""
    from backend.services.book_images import list_book_images

    try:
        return ok(
            list_book_images(
                db,
                book_id,
                limit=limit,
                offset=offset,
                chapter_id=chapter_id,
            )
        )
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))


@router.get("/{book_id}/images/search")
def search_book_figure_images(
    book_id: UUID,
    q: str = Query(..., min_length=1, max_length=1000, description="语义/关键词搜图"),
    limit: int = Query(24, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """词义搜图（单书）：向量 + caption/vision 关键词混合检索。"""
    from backend.services.image_search import search_images

    try:
        get_active_book(db, book_id)
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    book = get_active_book(db, book_id)
    blocked = _chapter_confirm_guard(book, "搜图")
    if blocked is not None:
        return blocked
    try:
        result = search_images(
            db,
            q.strip(),
            book_ids=[book_id],
            limit=limit,
            split_query=True,
        )
        result["book_id"] = str(book_id)
        return ok(result)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=500,
            content=fail(f"搜图失败: {exc}", code=500),
        )


@router.post("/{book_id}/images/confirm")
def confirm_book_images_extract(
    book_id: UUID,
    tier: str = Query("batch", pattern="^(batch|complex)$"),
    force: bool = Query(False),
    db: Session = Depends(get_db),
):
    """Confirm DocLayout/MinerU extracted figures, then queue Vision annotate."""
    from backend.services.vision_queue import confirm_images_and_start_vision

    try:
        book = get_active_book(db, book_id)
        blocked = _chapter_confirm_guard(book, "确认抽图")
        if blocked is not None:
            return blocked
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    try:
        out = confirm_images_and_start_vision(
            db,
            book_id,
            tier="complex" if tier == "complex" else "batch",
            force=force,
        )
        return ok(out)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return JSONResponse(
            status_code=500,
            content=fail(f"确认抽图失败: {exc}", code=500),
        )


@router.post("/{book_id}/images/annotate")
def annotate_book_figures(
    book_id: UUID,
    body: VisionAnnotateBookIn | None = None,
    db: Session = Depends(get_db),
):
    """Queue or run local VLM annotation for book figures (Ollama Qwen)."""
    from backend.adapters.vlm import VlmError
    from backend.core.config import get_settings
    from backend.services.vision_annotate import annotate_book_images
    from backend.services.vision_queue import enqueue_book_vision_annotate

    payload = body or VisionAnnotateBookIn()
    try:
        get_active_book(db, book_id)
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    book = get_active_book(db, book_id)
    blocked = _chapter_confirm_guard(book, "视觉批注")
    if blocked is not None:
        return blocked
    blocked = _images_confirm_guard(book, "视觉批注")
    if blocked is not None:
        return blocked
    if not get_settings().vision_enabled:
        return JSONResponse(status_code=400, content=fail("视觉批注未启用", code=400))

    if payload.async_mode:
        queued = enqueue_book_vision_annotate(
            book_id,
            tier=payload.tier,
            force=payload.force,
            limit=payload.limit,
            chapter_ids=[str(x) for x in payload.chapter_ids],
            only_missing=payload.only_missing,
        )
        return ok(queued or {"status": "disabled"})
    try:
        stats = annotate_book_images(
            db,
            book_id,
            tier=payload.tier,
            force=payload.force,
            limit=payload.limit,
            chapter_ids=list(payload.chapter_ids) or None,
            only_missing=payload.only_missing,
        )
        return ok(stats)
    except VlmError as exc:
        return JSONResponse(status_code=503, content=fail(str(exc), code=503))
    except DocumentNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(f"视觉批注失败: {exc}", code=500))


@router.post("/{book_id}/images/{block_id}/annotate")
def annotate_one_figure(
    book_id: UUID,
    block_id: UUID,
    body: VisionAnnotateBlockIn | None = None,
    db: Session = Depends(get_db),
):
    """Annotate a single figure with the local VLM."""
    from backend.adapters.vlm import VlmError
    from backend.core.config import get_settings
    from backend.services.vision_annotate import annotate_image_block
    from backend.tasks.vision import annotate_image_block_task

    payload = body or VisionAnnotateBlockIn()
    try:
        book = get_active_book(db, book_id)
        blocked = _chapter_confirm_guard(book, "视觉批注")
        if blocked is not None:
            return blocked
        blocked = _images_confirm_guard(book, "视觉批注")
        if blocked is not None:
            return blocked
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))
    if not get_settings().vision_enabled:
        return JSONResponse(status_code=400, content=fail("视觉批注未启用", code=400))

    if payload.async_mode:
        async_result = annotate_image_block_task.apply_async(
            args=[str(book_id), str(block_id), payload.tier, payload.force],
            queue="vision",
        )
        return ok(
            {
                "book_id": str(book_id),
                "block_id": str(block_id),
                "queue": "vision",
                "provider": "qwen",
                "celery_task_id": async_result.id,
                "status": "queued",
                "tier": payload.tier,
            }
        )
    try:
        out = annotate_image_block(
            db, book_id, block_id, tier=payload.tier, force=payload.force
        )
        return ok(out)
    except VlmError as exc:
        return JSONResponse(status_code=503, content=fail(str(exc), code=503))
    except DocumentNotFoundError as exc:
        msg = "图片不存在" if "image" in str(exc).lower() or "block" in str(exc) else "书籍不存在"
        return JSONResponse(status_code=404, content=fail(msg, code=404))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content=fail(f"视觉批注失败: {exc}", code=500))


@router.delete("/{book_id}/images/{block_id}")
def delete_book_figure_image(
    book_id: UUID,
    block_id: UUID,
    reason: str = Query("", max_length=200, description="可选：废图原因"),
    db: Session = Depends(get_db),
):
    """删除（废弃）教材插图：此后不参与列表/搜图/embedding/vision/教程创作。"""
    from backend.services.book_images import discard_book_image

    try:
        result = discard_book_image(db, book_id, block_id, reason=reason or "")
        return ok(result)
    except DocumentNotFoundError as exc:
        msg = "图片不存在" if "image" in str(exc).lower() or "block" in str(exc) else "书籍不存在"
        return JSONResponse(status_code=404, content=fail(msg, code=404))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=500,
            content=fail(f"删除图片失败: {exc}", code=500),
        )


@router.get("/{book_id}/images/{block_id}")
def get_book_figure_image(
    book_id: UUID,
    block_id: UUID,
    db: Session = Depends(get_db),
):
    """Stream a single book figure image (MinIO or parse ZIP fallback)."""
    from backend.services.book_images import open_book_image

    try:
        payload, content_type, filename = open_book_image(db, book_id, block_id)
    except DocumentNotFoundError as exc:
        msg = "图片不存在" if "image" in str(exc).lower() or "block" in str(exc) or "discarded" in str(exc).lower() else "书籍不存在"
        return JSONResponse(status_code=404, content=fail(msg, code=404))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=500,
            content=fail(f"读取图片失败: {exc}", code=500),
        )

    def iter_bytes():
        try:
            if hasattr(payload, "read"):
                while True:
                    chunk = payload.read(32 * 1024)
                    if not chunk:
                        break
                    yield chunk
            else:
                yield payload
        finally:
            close = getattr(payload, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            release = getattr(payload, "release_conn", None)
            if callable(release):
                try:
                    release()
                except Exception:
                    pass

    ascii_name = filename.encode("ascii", "ignore").decode("ascii").strip() or "image.bin"
    headers = {
        "Content-Disposition": (
            f"inline; filename=\"{ascii_name}\"; "
            f"filename*=UTF-8''{quote(filename)}"
        ),
        "Cache-Control": "public, max-age=86400",
    }
    return StreamingResponse(iter_bytes(), media_type=content_type, headers=headers)


@router.get("/{book_id}/file")
def download_book_file(book_id: UUID, db: Session = Depends(get_db)):
    try:
        book = get_active_book(db, book_id)
    except ParseNotFoundError:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))

    if book.file is None:
        return JSONResponse(status_code=404, content=fail("书籍文件不存在", code=404))

    file_obj = book.file
    try:
        obj = minio_client.get_object(file_obj.storage_path)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=500,
            content=fail(f"读取文件失败: {exc}", code=500),
        )

    def iter_file():
        try:
            while True:
                chunk = obj.read(32 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            obj.close()
            obj.release_conn()

    raw_name = file_obj.filename or "file"
    # Starlette encodes headers as latin-1; keep ASCII fallback + RFC5987 filename*.
    ascii_name = raw_name.encode("ascii", "ignore").decode("ascii").strip() or "file"
    ascii_name = ascii_name.replace('"', "").replace("\\", "")
    if not ascii_name.lower().endswith(tuple(f".{ext}" for ext in ("pdf", "epub", "bin"))):
        # preserve extension when stripping non-ascii leaves bare stem
        if "." in raw_name:
            ascii_name = f"{ascii_name}{raw_name[raw_name.rfind('.'):]}"
    disposition = (
        f"inline; filename=\"{ascii_name}\"; "
        f"filename*=UTF-8''{quote(raw_name)}"
    )
    headers = {
        "Content-Disposition": disposition,
    }
    return StreamingResponse(
        iter_file(),
        media_type=file_obj.content_type or "application/octet-stream",
        headers=headers,
    )
