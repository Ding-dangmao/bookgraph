"""Unit tests for trivial/fragment figure skip heuristics (no GPU)."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from backend.services.vision_annotate import assess_trivial_figure, _has_useful_caption


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_useful_caption_rejects_path_placeholder():
    assert _has_useful_caption("等待ACK")
    assert not _has_useful_caption("")
    assert not _has_useful_caption("[图片] images/page_157_img.png")
    assert not _has_useful_caption("images/page_157_1.jpg")


def test_tiny_blank_crop_is_trivial():
    img = Image.new("L", (120, 80), color=255)
    trivial, reason, _ = assess_trivial_figure(_png_bytes(img), caption="")
    assert trivial
    assert reason in {"tiny", "sparse", "empty", "tiny_bytes"}


def test_thin_stroke_strip_is_trivial():
    # Wide white canvas with a single curved-ish stroke (MinerU arrow scrap).
    img = Image.new("L", (520, 100), color=255)
    draw = ImageDraw.Draw(img)
    draw.arc([20, 10, 500, 180], start=200, end=340, fill=80, width=3)
    trivial, reason, metrics = assess_trivial_figure(_png_bytes(img), caption="")
    assert trivial, metrics
    assert reason in {"thin", "strip", "stroke", "sparse"}


def test_dense_diagram_is_kept():
    img = Image.new("L", (640, 480), color=255)
    draw = ImageDraw.Draw(img)
    # Filled nodes + thick links so ink_ratio stays well above the sparse floor.
    for cx, cy in ((120, 120), (320, 100), (520, 140), (220, 320), (420, 300)):
        draw.ellipse([cx - 50, cy - 50, cx + 50, cy + 50], outline=0, width=4)
        draw.ellipse([cx - 30, cy - 30, cx + 30, cy + 30], fill=40)
    for a, b in (
        ((170, 120), (270, 100)),
        ((370, 100), (470, 140)),
        ((220, 170), (220, 270)),
        ((320, 150), (220, 270)),
        ((320, 150), (420, 250)),
    ):
        draw.line([a, b], fill=0, width=5)
    # Shade a panel so the figure is clearly non-empty.
    draw.rectangle([40, 360, 600, 450], outline=0, width=3)
    draw.rectangle([50, 370, 200, 440], fill=90)
    draw.rectangle([220, 370, 370, 440], fill=120)
    draw.rectangle([390, 370, 540, 440], fill=70)
    trivial, reason, metrics = assess_trivial_figure(_png_bytes(img), caption="")
    assert not trivial, (reason, metrics)


def test_caption_protects_small_but_meaningful():
    img = Image.new("L", (400, 200), color=255)
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 390, 190], outline=0, width=3)
    draw.rectangle([30, 40, 370, 160], fill=60)
    draw.rectangle([50, 60, 180, 140], fill=200)
    trivial, reason, metrics = assess_trivial_figure(_png_bytes(img), caption="等待ACK")
    assert not trivial, (reason, metrics)
