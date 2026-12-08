"""Unit tests for vision annotation JSON normalize (no GPU)."""

from backend.services.vision_annotate import _normalize_annotation, _parse_json_object


def test_parse_json_object_strips_fence():
    raw = """```json
{"summary": "日线图", "confidence": 0.8}
```"""
    obj = _parse_json_object(raw)
    assert obj is not None
    assert obj["summary"] == "日线图"


def test_parse_json_object_tolerates_smart_quotes():
    # Missing ASCII opener; nested Chinese quotes (common Qwen slip).
    raw = '{\n  "summary": “宝宝”日线,\n  "confidence": 0.9\n}'.replace(
        "日线,", '日线.",'
    )
    # equivalent to: "summary": “宝宝”日线.",
    raw = '{\n  "summary": “宝宝”日线.",\n  "confidence": 0.9\n}'
    obj = _parse_json_object(raw)
    assert obj is not None
    assert "宝宝" in obj["summary"]


def test_normalize_annotation_keeps_entities_and_relations():
    raw = {
        "fig_type": "candlestick_chart",
        "summary": "深深宝A日线三均线",
        "entities": [{"name": "深深宝A", "type": "stock"}, {"name": "", "type": "x"}],
        "attributes": {"period": "日线", "indicators": ["MA13", "MA34"], "notes": ""},
        "relations": [{"from": "MA13", "to": "MA55", "type": "follows"}],
        "teaching_point": "展示13/34/55排列",
        "keywords": ["135", "日线"],
        "ocr_text": "MA13",
        "confidence": 1.5,
    }
    out = _normalize_annotation(raw, model="qwen3.5:9b", tier="batch")
    assert out["model"] == "qwen3.5:9b"
    assert out["tier"] == "batch"
    assert out["confidence"] == 1.0
    assert out["entities"] == [{"name": "深深宝A", "type": "stock"}]
    assert out["relations"][0]["from"] == "MA13"
    assert "135" in out["keywords"]
    assert out["attributes"]["period"] == "日线"
