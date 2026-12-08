#!/usr/bin/env python3
"""DocLayout-YOLO figure extraction smoke test (bbox → crop + provenance).

Does NOT run VLM/OCR. Crops include adjacent figure captions when detected.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
from PIL import Image, ImageDraw
from ultralytics import YOLO

_OCR = None  # lazy RapidOCR singleton

# Picture body classes (crop targets)
FIGURE_CLASSES = {"image", "image_block"}
# Caption / note classes — attach to nearest figure, expand crop
CAPTION_CLASSES = {"image_caption", "image_footnote"}


@dataclass
class Det:
    cls: str
    conf: float
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def area(self) -> float:
        return max(0.0, self.x1 - self.x0) * max(0.0, self.y1 - self.y0)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0


def expand_box(
    d: Det,
    w: int,
    h: int,
    pad_ratio: float,
    *,
    extra_bottom: float = 0.0,
) -> Det:
    bw, bh = d.x1 - d.x0, d.y1 - d.y0
    pad_x = bw * pad_ratio
    pad_y = bh * pad_ratio
    return Det(
        cls=d.cls,
        conf=d.conf,
        x0=max(0.0, d.x0 - pad_x),
        y0=max(0.0, d.y0 - pad_y),
        x1=min(float(w), d.x1 + pad_x),
        y1=min(float(h), d.y1 + pad_y + extra_bottom),
    )


def iou(a: Det, b: Det) -> float:
    ix0, iy0 = max(a.x0, b.x0), max(a.y0, b.y0)
    ix1, iy1 = min(a.x1, b.x1), min(a.y1, b.y1)
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    union = a.area + b.area - inter
    return inter / union if union > 0 else 0.0


def h_overlap_ratio(a: Det, b: Det) -> float:
    """Intersection-over-min-width along X."""
    ix0, ix1 = max(a.x0, b.x0), min(a.x1, b.x1)
    inter = max(0.0, ix1 - ix0)
    min_w = min(a.x1 - a.x0, b.x1 - b.x0)
    return inter / min_w if min_w > 0 else 0.0


def near(a: Det, b: Det, gap: float) -> bool:
    if a.x1 + gap < b.x0 or b.x1 + gap < a.x0:
        return False
    if a.y1 + gap < b.y0 or b.y1 + gap < a.y0:
        return False
    return True


def merge_boxes(dets: list[Det], gap: float) -> list[Det]:
    """Greedy merge of overlapping / adjacent figure fragments."""
    if not dets:
        return []
    boxes = sorted(dets, key=lambda d: d.area, reverse=True)
    used = [False] * len(boxes)
    out: list[Det] = []
    for i, a in enumerate(boxes):
        if used[i]:
            continue
        cluster = [a]
        used[i] = True
        changed = True
        while changed:
            changed = False
            for j, b in enumerate(boxes):
                if used[j]:
                    continue
                if any(iou(c, b) > 0.05 or near(c, b, gap) for c in cluster):
                    cluster.append(b)
                    used[j] = True
                    changed = True
        x0 = min(c.x0 for c in cluster)
        y0 = min(c.y0 for c in cluster)
        x1 = max(c.x1 for c in cluster)
        y1 = max(c.y1 for c in cluster)
        conf = max(c.conf for c in cluster)
        cls = max(cluster, key=lambda c: c.area).cls
        out.append(Det(cls=cls, conf=conf, x0=x0, y0=y0, x1=x1, y1=y1))
    return sorted(out, key=lambda d: (d.y0, d.x0))


def attach_captions(
    figures: list[Det],
    captions: list[Det],
    *,
    max_gap: float,
    min_h_overlap: float = 0.25,
) -> list[tuple[Det, list[Det]]]:
    """Attach captions above/below a figure; return (union_box, caption_list)."""
    used_cap = set()
    paired: list[tuple[Det, list[Det]]] = []
    for fig in figures:
        caps: list[Det] = []
        for ci, cap in enumerate(captions):
            if ci in used_cap:
                continue
            if h_overlap_ratio(fig, cap) < min_h_overlap:
                continue
            # caption below figure
            below = cap.y0 >= fig.y0 and (cap.y0 - fig.y1) <= max_gap
            # caption above figure (rare)
            above = cap.y1 <= fig.y1 and (fig.y0 - cap.y1) <= max_gap
            if below or above:
                caps.append(cap)
                used_cap.add(ci)
        if caps:
            x0 = min([fig.x0] + [c.x0 for c in caps])
            y0 = min([fig.y0] + [c.y0 for c in caps])
            x1 = max([fig.x1] + [c.x1 for c in caps])
            y1 = max([fig.y1] + [c.y1 for c in caps])
            union = Det(cls=fig.cls, conf=fig.conf, x0=x0, y0=y0, x1=x1, y1=y1)
        else:
            union = fig
        paired.append((union, caps))
    return paired


def render_page(doc: fitz.Document, page_index: int, dpi: int) -> Image.Image:
    page = doc.load_page(page_index)
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _px_to_pdf_rect(x0: float, y0: float, x1: float, y1: float, dpi: int) -> fitz.Rect:
    """Render-pixel bbox → PDF point rect (origin top-left of page)."""
    s = 72.0 / float(dpi)
    return fitz.Rect(x0 * s, y0 * s, x1 * s, y1 * s)


def _normalize_text_blob(raw: str) -> str:
    lines = []
    for line in (raw or "").splitlines():
        s = " ".join(line.split())
        if s:
            lines.append(s)
    return "\n".join(lines).strip()


def extract_text_in_bbox(
    page: fitz.Page,
    bbox_xyxy: tuple[float, float, float, float],
    *,
    dpi: int,
    pad_px: float = 8.0,
) -> str:
    """Pull embedded PDF text inside a render-space bbox (no OCR)."""
    x0, y0, x1, y1 = bbox_xyxy
    rect = _px_to_pdf_rect(x0 - pad_px, y0 - pad_px, x1 + pad_px, y1 + pad_px, dpi)
    rect = rect & page.rect
    if rect.is_empty or rect.get_area() <= 0:
        return ""
    return _normalize_text_blob(page.get_text("text", clip=rect) or "")


def get_ocr():
    global _OCR
    if _OCR is False:
        return None
    if _OCR is None:
        try:
            from rapidocr_onnxruntime import RapidOCR

            _OCR = RapidOCR()
        except Exception as exc:  # noqa: BLE001
            print(f"OCR unavailable: {exc}", flush=True)
            _OCR = False
            return None
    return _OCR


def ocr_image_region(page_img: Image.Image, bbox_xyxy: tuple[float, float, float, float]) -> str:
    """OCR a crop when PDF has no text layer / empty clip."""
    engine = get_ocr()
    if engine is None:
        return ""
    x0, y0, x1, y1 = [int(v) for v in bbox_xyxy]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(page_img.width, x1), min(page_img.height, y1)
    if x1 <= x0 or y1 <= y0:
        return ""
    crop = page_img.crop((x0, y0, x1, y1))
    import numpy as np

    result, _ = engine(np.asarray(crop.convert("RGB")))
    if not result:
        return ""
    # result rows: [box, text, score]
    lines = [str(row[1]).strip() for row in result if row and row[1]]
    return _normalize_text_blob("\n".join(lines))


def resolve_caption_text(
    *,
    page: fitz.Page,
    page_img: Image.Image,
    bbox_xyxy: tuple[float, float, float, float],
    dpi: int,
    use_ocr: bool,
) -> tuple[str, str]:
    """Prefer PDF text layer; optionally OCR. Returns (text, source)."""
    txt = extract_text_in_bbox(page, bbox_xyxy, dpi=dpi)
    if txt:
        return txt, "pdf_text"
    if use_ocr:
        ocr_txt = ocr_image_region(page_img, bbox_xyxy)
        if ocr_txt:
            return ocr_txt, "ocr"
    return "", "none"


def parse_figure_caption_text(text: str) -> dict[str, str]:
    """Best-effort split of 图号 / 标题 from caption blob."""
    import re

    t = (text or "").strip()
    out = {"caption_text": t, "figure_id": "", "figure_title": ""}
    if not t:
        return out
    # e.g. 图 1-20 端到端吞吐量  / 图1.15 xxx / Figure 1-3 xxx
    m = re.search(
        r"(图\s*[\d０-９]+(?:\s*[-–—・.．]\s*[\d０-９]+)?|"
        r"Figure\s*[\d]+(?:\s*[-–—.]\s*[\d]+)?)\s*(.*)$",
        t,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m:
        out["figure_id"] = re.sub(r"\s+", "", m.group(1))
        out["figure_title"] = " ".join((m.group(2) or "").split())
        return out
    # caption may be "a) ..." without 图号; keep whole as title
    out["figure_title"] = " ".join(t.split())
    return out


def boxes_from_result(r0: Any) -> tuple[list[Det], list[Det]]:
    names = r0.names
    figs: list[Det] = []
    caps: list[Det] = []
    if r0.boxes is None:
        return figs, caps
    for box in r0.boxes:
        cls_id = int(box.cls.item())
        name = str(names.get(cls_id, cls_id))
        xyxy = box.xyxy[0].tolist()
        d = Det(
            cls=name,
            conf=float(box.conf.item()),
            x0=float(xyxy[0]),
            y0=float(xyxy[1]),
            x1=float(xyxy[2]),
            y1=float(xyxy[3]),
        )
        if name in FIGURE_CLASSES:
            figs.append(d)
        elif name in CAPTION_CLASSES:
            caps.append(d)
    return figs, caps


def detect_layout_batch(
    model: YOLO,
    page_imgs: list[Image.Image],
    *,
    conf: float,
    iou: float,
    imgsz: int,
    device: str,
) -> list[tuple[list[Det], list[Det]]]:
    """Run YOLO on a batch of page images (single GPU)."""
    if not page_imgs:
        return []
    results = model.predict(
        page_imgs,
        imgsz=imgsz,
        conf=conf,
        iou=iou,
        device=device,
        verbose=False,
    )
    return [boxes_from_result(r) for r in results]


def process_one_page(
    *,
    doc: fitz.Document,
    page_1based: int,
    page_img: Image.Image,
    raw_figs: list[Det],
    raw_caps: list[Det],
    args: argparse.Namespace,
    out_dir: Path,
    crop_dir: Path,
    viz_dir: Path,
) -> list[dict]:
    """CPU-side: merge, caption attach, crop, text/OCR, write files."""
    idx = page_1based - 1
    page = doc.load_page(idx)
    w, h = page_img.size
    expanded = [expand_box(d, w, h, args.pad_ratio) for d in raw_figs]
    merged = merge_boxes(expanded, gap=args.merge_gap)
    merged = [d for d in merged if d.area >= args.min_area]
    paired = attach_captions(merged, raw_caps, max_gap=args.caption_gap)

    viz = page_img.copy() if args.save_viz else None
    draw = ImageDraw.Draw(viz) if viz else None
    records: list[dict] = []

    for fi, (d, caps) in enumerate(paired, start=1):
        if not caps:
            d = expand_box(d, w, h, 0.0, extra_bottom=args.extra_bottom)
        box = (int(d.x0), int(d.y0), int(d.x1), int(d.y1))
        crop = page_img.crop(box)
        stem = f"p{page_1based:04d}_f{fi:02d}_{d.cls}"
        png_path = crop_dir / f"{stem}.png"
        crop.save(png_path, format="PNG", optimize=True)
        if draw is not None:
            draw.rectangle(box, outline=(255, 64, 0), width=4)
            label = f"{d.cls} {d.conf:.2f}"
            if caps:
                label += f"+cap{len(caps)}"
            draw.text((box[0] + 4, box[1] + 4), label, fill=(255, 64, 0))
            for c in caps:
                draw.rectangle(
                    (int(c.x0), int(c.y0), int(c.x1), int(c.y1)),
                    outline=(0, 160, 255),
                    width=3,
                )

        caption_parts: list[str] = []
        caption_box_recs: list[dict] = []
        text_sources: list[str] = []
        for c in caps:
            txt, src = resolve_caption_text(
                page=page,
                page_img=page_img,
                bbox_xyxy=(c.x0, c.y0, c.x1, c.y1),
                dpi=args.dpi,
                use_ocr=args.ocr,
            )
            if txt:
                caption_parts.append(txt)
                text_sources.append(src)
            caption_box_recs.append(
                {
                    "class": c.cls,
                    "confidence": round(c.conf, 4),
                    "bbox_xyxy": [
                        round(c.x0, 1),
                        round(c.y0, 1),
                        round(c.x1, 1),
                        round(c.y1, 1),
                    ],
                    "text": txt,
                    "text_source": src,
                }
            )
        if not any(caption_parts):
            band_y0 = max(0.0, d.y1 - args.extra_bottom)
            band_y1 = min(float(h), d.y1 + max(args.caption_gap, args.extra_bottom))
            fallback, src = resolve_caption_text(
                page=page,
                page_img=page_img,
                bbox_xyxy=(d.x0, band_y0, d.x1, band_y1),
                dpi=args.dpi,
                use_ocr=args.ocr,
            )
            if fallback:
                caption_parts.append(fallback)
                text_sources.append(src)

        under, under_src = resolve_caption_text(
            page=page,
            page_img=page_img,
            bbox_xyxy=(
                d.x0,
                max(0.0, d.y1 - 10),
                d.x1,
                min(float(h), d.y1 + args.caption_gap),
            ),
            dpi=args.dpi,
            use_ocr=False,  # avoid OCR whole under-band unless needed
        )
        if under:
            for line in under.splitlines():
                if (
                    ("图" in line or "Figure" in line or "figure" in line.lower())
                    and line not in caption_parts
                ):
                    caption_parts.append(line)
                    text_sources.append(under_src)

        # Scanned books: do NOT OCR figure names here — parse-stage
        # (MinerU / DeepSeek OCR) fills caption via enrich_doclayout_figure_names_from_parse.

        caption_blob = "\n".join(p for p in caption_parts if p).strip()
        parsed = parse_figure_caption_text(caption_blob)
        rec = {
            "id": stem,
            "book_id": args.book_id,
            "book_title": args.book_title,
            "source_pdf": str(Path(args.pdf).resolve()),
            "page": page_1based,
            "page_index0": idx,
            "dpi": args.dpi,
            "page_size": {"w": w, "h": h},
            "class": d.cls,
            "confidence": round(d.conf, 4),
            "bbox_xyxy": [round(d.x0, 1), round(d.y0, 1), round(d.x1, 1), round(d.y1, 1)],
            "bbox_norm": [
                round(d.x0 / w, 6),
                round(d.y0 / h, 6),
                round(d.x1 / w, 6),
                round(d.y1 / h, 6),
            ],
            "area_px": int(d.area),
            "caption_attached": len(caps),
            "caption_boxes": caption_box_recs,
            "caption_text": parsed["caption_text"],
            "figure_id": parsed["figure_id"],
            "figure_title": parsed["figure_title"],
            "caption_text_source": ",".join(sorted(set(text_sources))) if text_sources else "none",
            "crop_path": str(png_path.relative_to(out_dir)),
            "detector": "DocLayout-YOLO-universal",
            "raw_figures": len(raw_figs),
            "raw_captions": len(raw_caps),
            "extracted_at": datetime.now(timezone.utc).isoformat(),
        }
        records.append(rec)
        (crop_dir / f"{stem}.json").write_text(
            json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    if viz is not None:
        viz.save(viz_dir / f"p{page_1based:04d}.jpg", quality=85)

    n_cap = sum(1 for _, caps in paired if caps)
    n_txt = sum(1 for r in records if r.get("caption_text"))
    print(
        f"page {page_1based}: figs={len(raw_figs)} caps={len(raw_caps)} "
        f"kept={len(paired)} with_caption={n_cap} text={n_txt}",
        flush=True,
    )
    return records


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--weights", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--book-id", default="")
    ap.add_argument("--book-title", default="")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--start-page", type=int, default=1, help="1-based inclusive")
    ap.add_argument("--end-page", type=int, default=40, help="1-based inclusive")
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--iou", type=float, default=0.5)
    ap.add_argument("--imgsz", type=int, default=1280)
    ap.add_argument("--pad-ratio", type=float, default=0.02)
    ap.add_argument("--merge-gap", type=float, default=24.0, help="px at render DPI")
    ap.add_argument(
        "--caption-gap",
        type=float,
        default=120.0,
        help="max vertical gap (px) to attach image_caption",
    )
    ap.add_argument(
        "--extra-bottom",
        type=float,
        default=40.0,
        help="extra bottom pad px when no caption detected (catch truncated 图名)",
    )
    ap.add_argument("--min-area", type=float, default=80000.0)
    ap.add_argument("--device", default="0")
    ap.add_argument("--save-viz", action="store_true")
    ap.add_argument(
        "--ocr",
        action="store_true",
        help="Deprecated/no-op: figure names for scans belong to parse-stage OCR",
    )
    ap.add_argument(
        "--render-workers",
        type=int,
        default=4,
        help="Parallel PDF page render threads (CPU)",
    )
    ap.add_argument(
        "--batch-size",
        type=int,
        default=4,
        help="Pages per YOLO GPU batch (keep small on single 4090)",
    )
    ap.add_argument(
        "--post-workers",
        type=int,
        default=4,
        help="Parallel crop/save/text workers after detect",
    )
    args = ap.parse_args()

    out_dir = Path(args.out)
    crop_dir = out_dir / "crops"
    viz_dir = out_dir / "viz"
    crop_dir.mkdir(parents=True, exist_ok=True)
    if args.save_viz:
        viz_dir.mkdir(parents=True, exist_ok=True)

    model = YOLO(args.weights)
    print("classes:", model.names, flush=True)
    if args.ocr:
        get_ocr()  # warm-up / fail early

    doc = fitz.open(args.pdf)
    n_pages = doc.page_count
    start = max(1, args.start_page)
    end = min(n_pages, args.end_page)
    page_ids = list(range(start, end + 1))
    print(
        f"PDF pages={n_pages} run={start}-{end} dpi={args.dpi} "
        f"render_workers={args.render_workers} batch={args.batch_size} "
        f"post_workers={args.post_workers} ocr={args.ocr}",
        flush=True,
    )

    # 1) parallel render
    rendered: dict[int, Image.Image] = {}

    def _render(p1: int) -> tuple[int, Image.Image]:
        # each thread opens its own doc handle (fitz is not fully thread-safe sharing)
        local = fitz.open(args.pdf)
        try:
            return p1, render_page(local, p1 - 1, args.dpi)
        finally:
            local.close()

    with ThreadPoolExecutor(max_workers=max(1, args.render_workers)) as pool:
        futs = [pool.submit(_render, p) for p in page_ids]
        for fut in as_completed(futs):
            p1, img = fut.result()
            rendered[p1] = img
            print(f"rendered page {p1}", flush=True)

    # 2) GPU detect in batches (serial batches on one card — safer for 4090)
    detections: dict[int, tuple[list[Det], list[Det]]] = {}
    batch_size = max(1, args.batch_size)
    for i in range(0, len(page_ids), batch_size):
        chunk = page_ids[i : i + batch_size]
        imgs = [rendered[p] for p in chunk]
        outs = detect_layout_batch(
            model,
            imgs,
            conf=args.conf,
            iou=args.iou,
            imgsz=args.imgsz,
            device=args.device,
        )
        for p1, pair in zip(chunk, outs):
            detections[p1] = pair
        print(f"detected batch pages {chunk[0]}-{chunk[-1]}", flush=True)

    # 3) parallel postprocess (crop / text / OCR)
    records: list[dict] = []

    def _post(p1: int) -> list[dict]:
        figs, caps = detections[p1]
        # reopen pdf per worker for thread safety
        local = fitz.open(args.pdf)
        try:
            return process_one_page(
                doc=local,
                page_1based=p1,
                page_img=rendered[p1],
                raw_figs=figs,
                raw_caps=caps,
                args=args,
                out_dir=out_dir,
                crop_dir=crop_dir,
                viz_dir=viz_dir,
            )
        finally:
            local.close()

    with ThreadPoolExecutor(max_workers=max(1, args.post_workers)) as pool:
        futs = [pool.submit(_post, p) for p in page_ids]
        for fut in as_completed(futs):
            records.extend(fut.result())

    records.sort(key=lambda r: (r["page"], r["id"]))

    manifest = {
        "book_id": args.book_id,
        "book_title": args.book_title,
        "pdf": str(Path(args.pdf).resolve()),
        "weights": str(Path(args.weights).resolve()),
        "pages": [start, end],
        "dpi": args.dpi,
        "figure_classes": sorted(FIGURE_CLASSES),
        "caption_classes": sorted(CAPTION_CLASSES),
        "pad_ratio": args.pad_ratio,
        "merge_gap": args.merge_gap,
        "caption_gap": args.caption_gap,
        "extra_bottom": args.extra_bottom,
        "ocr": args.ocr,
        "render_workers": args.render_workers,
        "batch_size": args.batch_size,
        "post_workers": args.post_workers,
        "count": len(records),
        "with_caption": sum(1 for r in records if r["caption_attached"] > 0),
        "with_caption_text": sum(1 for r in records if r.get("caption_text")),
        "items": records,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"DONE crops={len(records)} with_caption={manifest['with_caption']} "
        f"with_text={manifest['with_caption_text']} -> {out_dir}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
