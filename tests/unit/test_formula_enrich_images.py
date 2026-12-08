"""Unit tests for preserving MinerU images across formula enrich rewrite."""

from backend.services.formula_enrich import merge_items_preserving_images


def test_merge_appends_missing_images_sorted_by_page():
    ocr = [
        {"type": "paragraph", "text": "a", "page_idx": 0, "bbox": [0, 0.1, 1, 0.2]},
        {"type": "paragraph", "text": "b", "page_idx": 2, "bbox": [0, 0.1, 1, 0.2]},
    ]
    images = [
        {
            "type": "image",
            "text": "[图片] images/page_1_image_1.jpg",
            "page_idx": 1,
            "image_source": "images/page_1_image_1.jpg",
            "bbox": [0, 0.5, 1, 0.9],
        },
        {
            "type": "image",
            "text": "[图片] images/page_0_image_1.jpg",
            "page_idx": 0,
            "image_source": "images/page_0_image_1.jpg",
            "bbox": [0, 0.8, 1, 0.95],
        },
    ]
    merged = merge_items_preserving_images(ocr, images)
    assert len(merged) == 4
    assert [m["type"] for m in merged] == ["paragraph", "image", "image", "paragraph"]
    assert merged[1]["image_source"].endswith("page_0_image_1.jpg")
    assert merged[2]["page_idx"] == 1


def test_merge_skips_duplicate_basenames():
    ocr = [
        {
            "type": "image",
            "text": "[图片] x",
            "page_idx": 0,
            "image_source": "images/page_0_image_1.jpg",
        }
    ]
    images = [
        {
            "type": "image",
            "page_idx": 0,
            "image_source": "images/page_0_image_1.jpg",
        }
    ]
    merged = merge_items_preserving_images(ocr, images)
    assert len(merged) == 1
