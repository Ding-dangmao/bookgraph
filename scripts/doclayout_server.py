#!/usr/bin/env python3
"""Host-side DocLayout-YOLO HTTP service (GPU).

Worker containers call this during parse so figure extraction can run in
parallel with MinerU text parse.

Optimizations (see docs/DocLayout_OPTIMIZATIONS.md):
  - YOLO weights loaded once and kept on GPU (DOCLAYOUT_PRELOAD=1 default)
  - Page-batch detect via DOCLAYOUT_BATCH (2060: set to 1)
  - No per-request OCR (captions from PDF text layer / parse stage)

  uvicorn scripts.doclayout_server:app --host 0.0.0.0 --port 18900

Or:
  python scripts/doclayout_server.py --port 18900
"""

from __future__ import annotations

import argparse
import base64
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import JSONResponse

app = FastAPI(title="DocLayout figure extract", version="0.2.0")

_DEFAULT_WEIGHTS = (
    ROOT
    / "data/doclayout_test/weights/universal/DocLayout-YOLO-universal.pt"
)

_model = None
_model_lock = threading.Lock()
_model_path: str | None = None


def _weights_path() -> Path:
    return Path(os.environ.get("DOCLAYOUT_WEIGHTS", str(_DEFAULT_WEIGHTS)))


def get_model():
    """Load YOLO once; reuse across requests (critical for 2060 latency)."""
    global _model, _model_path
    weights = _weights_path()
    with _model_lock:
        if _model is not None and _model_path == str(weights):
            return _model
        if not weights.is_file():
            raise FileNotFoundError(f"weights missing: {weights}")
        from ultralytics import YOLO

        _model = YOLO(str(weights))
        _model_path = str(weights)
        # Warmup optional small forward is skipped; first real page warms CUDA.
        return _model


@app.on_event("startup")
def _startup_preload() -> None:
    if os.environ.get("DOCLAYOUT_PRELOAD", "1") not in {"1", "true", "TRUE", "yes"}:
        return
    try:
        get_model()
    except Exception as exc:  # noqa: BLE001
        # Keep server up so /health still answers; extract will surface error.
        print(f"DocLayout preload failed: {exc}", flush=True)


@app.get("/health")
def health() -> dict:
    loaded = _model is not None
    return {
        "ok": True,
        "service": "doclayout",
        "version": "0.2.0",
        "model_loaded": loaded,
        "weights": _model_path or str(_weights_path()),
        "batch": int(os.environ.get("DOCLAYOUT_BATCH", "4")),
        "device": os.environ.get("DOCLAYOUT_DEVICE", "0"),
    }


@app.post("/v1/extract")
async def extract(
    file: UploadFile = File(...),
    start_page: int = Form(1),
    end_page: int = Form(0),
    dpi: int = Form(300),
    conf: float = Form(0.25),
    ocr: bool = Form(False),  # ignored: captions for scans come from parse stage
    book_id: str = Form(""),
    book_title: str = Form(""),
) -> JSONResponse:
    """Extract whole figures; PDF text-layer captions only (no OCR)."""
    import fitz
    from types import SimpleNamespace

    from doclayout_extract_figures import (  # type: ignore
        detect_layout_batch,
        process_one_page,
        render_page,
    )

    try:
        model = get_model()
    except FileNotFoundError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    raw = await file.read()
    if not raw:
        return JSONResponse({"ok": False, "error": "empty pdf"}, status_code=400)

    with tempfile.TemporaryDirectory(prefix="doclayout_svc_") as td:
        pdf_path = Path(td) / "book.pdf"
        pdf_path.write_bytes(raw)
        out_dir = Path(td) / "out"
        crop_dir = out_dir / "crops"
        viz_dir = out_dir / "viz"
        crop_dir.mkdir(parents=True, exist_ok=True)

        doc = fitz.open(pdf_path)
        n = doc.page_count
        start = max(1, int(start_page))
        end = int(end_page) if int(end_page) > 0 else n
        end = min(n, end)
        page_ids = list(range(start, end + 1))

        args = SimpleNamespace(
            book_id=book_id,
            book_title=book_title,
            pdf=str(pdf_path),
            dpi=dpi,
            pad_ratio=0.03,
            merge_gap=28.0,
            caption_gap=160.0,
            extra_bottom=60.0,
            min_area=80000.0,
            ocr=False,  # never OCR here; scanned figure names → parse stage
            save_viz=False,
            conf=conf,
            iou=0.5,
            imgsz=1280,
            device=os.environ.get("DOCLAYOUT_DEVICE", "0"),
        )

        rendered = {p: render_page(doc, p - 1, dpi) for p in page_ids}
        batch = max(1, int(os.environ.get("DOCLAYOUT_BATCH", "4")))
        detections: dict[int, tuple] = {}
        for i in range(0, len(page_ids), batch):
            chunk = page_ids[i : i + batch]
            outs = detect_layout_batch(
                model,
                [rendered[p] for p in chunk],
                conf=args.conf,
                iou=args.iou,
                imgsz=args.imgsz,
                device=args.device,
            )
            for p1, pair in zip(chunk, outs):
                detections[p1] = pair

        items = []
        for p1 in page_ids:
            figs, caps = detections[p1]
            recs = process_one_page(
                doc=doc,
                page_1based=p1,
                page_img=rendered[p1],
                raw_figs=figs,
                raw_caps=caps,
                args=args,
                out_dir=out_dir,
                crop_dir=crop_dir,
                viz_dir=viz_dir,
            )
            for rec in recs:
                png = out_dir / rec["crop_path"]
                b64 = base64.b64encode(png.read_bytes()).decode("ascii") if png.is_file() else ""
                items.append({**rec, "image_b64": b64, "image_mime": "image/png"})

        doc.close()
        return JSONResponse(
            {
                "ok": True,
                "pages": [start, end],
                "count": len(items),
                "items": items,
            }
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=18900)
    args = ap.parse_args()
    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
