"""EPUB TOC markdown-link → heading promotion."""

from backend.services.mineru_persist import (
    infer_heading_level_from_title,
    promote_epub_style_headings,
)


def test_infer_heading_levels():
    assert infer_heading_level_from_title("上篇　内观自己，摆脱焦虑") == 1
    assert infer_heading_level_from_title("第一章　大脑——一切问题的起源") == 2
    assert infer_heading_level_from_title("第一节　焦虑：焦虑的根源") == 3
    assert infer_heading_level_from_title("自序　开启自我改变的原动力") == 1


def test_promote_body_titles_after_toc():
    items = [
        {"type": "paragraph", "text": "版权页"},
        {"type": "paragraph", "text": "目录"},
        {"type": "paragraph", "text": "[自序　开启自我改变的原动力](#epub-aaa111)"},
        {"type": "paragraph", "text": "[上篇　内观自己](#epub-bbb222)"},
        {"type": "paragraph", "text": "[第一章　大脑](#epub-ccc333)"},
        {"type": "paragraph", "text": "[第一节　重新认识](#epub-ddd444)"},
        {"type": "paragraph", "text": "广告"},
        {"type": "paragraph", "text": "[自序　开启自我改变的原动力](#epub-eee555)"},
        {"type": "paragraph", "text": "自序正文一段"},
        {"type": "paragraph", "text": "[上篇　内观自己](#epub-fff666)"},
        {"type": "paragraph", "text": "[第一章　大脑](#epub-abc777)"},
        {"type": "paragraph", "text": "章正文"},
        {"type": "paragraph", "text": "[第一节　重新认识](#epub-def888)"},
        {"type": "paragraph", "text": "节正文"},
    ]

    out = promote_epub_style_headings(items)
    # TOC entries stay paragraphs
    assert out[2]["type"] == "paragraph"
    assert out[3]["type"] == "paragraph"
    # Body promotions
    assert out[7]["type"] == "heading"
    assert out[7]["text"] == "自序　开启自我改变的原动力"
    assert out[7]["text_level"] == 1
    assert out[9]["type"] == "heading"
    assert out[9]["text_level"] == 1
    assert out[10]["type"] == "heading"
    assert out[10]["text_level"] == 2
    assert out[12]["type"] == "heading"
    assert out[12]["text_level"] == 3
    # Plain body stays paragraph
    assert out[8]["type"] == "paragraph"
    assert out[11]["type"] == "paragraph"
