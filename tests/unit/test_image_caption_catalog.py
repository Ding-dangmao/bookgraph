"""Unit tests for figure caption + catalog helpers (no DB)."""

from types import SimpleNamespace

from backend.services.book_images import caption_for_image_block


def test_caption_from_mineru_nested_captions():
    block = SimpleNamespace(
        content="[图片] images/page_15_image_4.jpg",
        source_metadata={
            "captions": [{"bbox": [0, 0, 1, 1], "content": "图1-1 华映日线图"}],
        },
    )
    assert caption_for_image_block(block) == "图1-1 华映日线图"


def test_caption_falls_back_to_plain_content():
    block = SimpleNamespace(
        content="示意图说明",
        source_metadata={},
    )
    assert caption_for_image_block(block) == "示意图说明"


def test_caption_skips_path_placeholder():
    block = SimpleNamespace(
        content="[图片] images/page_0_image_1.jpg",
        source_metadata={"captions": []},
    )
    assert caption_for_image_block(block) is None
