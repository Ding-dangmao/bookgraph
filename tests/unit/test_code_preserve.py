"""Unit tests for code_preserve helpers (no DB)."""

from backend.services.code_preserve import (
    expand_content_items,
    items_from_markdown_with_code,
    resolve_parse_options,
    split_fenced_segments,
)


def test_resolve_code_preserve_mode():
    opts = resolve_parse_options({"parse_mode": "code_preserve"})
    assert opts["parse_mode"] == "code_preserve"
    assert opts["promote_fenced_code"] is True
    assert opts.get("tier")


def test_split_fenced_segments():
    text = "Intro\n\n```c\nint main() {\n  return 0;\n}\n```\n\nOutro"
    segs = split_fenced_segments(text)
    types = [s["type"] for s in segs]
    assert types == ["paragraph", "code", "paragraph"]
    assert "int main" in segs[1]["text"]
    assert segs[1].get("language") == "c"


def test_markdown_items_emit_code():
    md = "# Title\n\nHello\n\n```cpp\nvoid f() {}\n```\n"
    items = items_from_markdown_with_code(md)
    assert items[0]["type"] == "heading"
    assert any(i["type"] == "code" for i in items)


def test_expand_promotes_fence_in_paragraph():
    items = [
        {
            "type": "paragraph",
            "text": "see:\n```\nfoo();\n```\ndone",
            "page_idx": 1,
        }
    ]
    out = expand_content_items(items)
    assert any(i["type"] == "code" for i in out)
    assert any(i["type"] == "paragraph" for i in out)
