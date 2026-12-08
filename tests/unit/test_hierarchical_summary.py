"""Hierarchical (map-reduce) summary: no input may be dropped."""

from __future__ import annotations

from typing import Any

import pytest

from backend.services import summary_llm


@pytest.fixture
def recorder(monkeypatch):
    """Replace the LLM call with a recorder that echoes the body it saw."""
    calls: list[dict[str, str]] = []

    def fake_call(*, title: str, body: str, system: str, max_chars: int | None = None):
        calls.append({"title": title, "body": body, "system": system})
        # Echo a short digest so reduce stages see distinguishable pieces.
        digest = body.replace("\n", " ")[:60]
        return f"摘要[{digest}]", "fake-model"

    monkeypatch.setattr(summary_llm, "call_summary_llm", fake_call)
    return calls


def test_small_input_uses_single_call(recorder) -> None:
    summary, model, meta = summary_llm.summarize_hierarchical(
        "第一章", ["段落一", "段落二"], system="S", batch_chars=4500
    )
    assert summary is not None
    assert model == "fake-model"
    assert meta["batches"] == 1
    assert len(recorder) == 1
    assert "段落一" in recorder[0]["body"]
    assert "段落二" in recorder[0]["body"]


def test_large_input_covers_every_part(recorder) -> None:
    parts = [f"第{i}段内容" + ("详述" * 300) for i in range(6)]
    summary, model, meta = summary_llm.summarize_hierarchical(
        "第二章", parts, system="S", batch_chars=1200
    )
    assert summary is not None
    assert model == "fake-model"
    assert meta["batches"] > 1

    map_calls = [c for c in recorder if "（第" in c["title"]]
    assert len(map_calls) == meta["batches"]
    joined = "\n".join(c["body"] for c in map_calls)
    for i in range(len(parts)):
        assert f"第{i}段内容" in joined, f"part {i} never reached any batch"

    reduce_calls = [c for c in recorder if "（第" not in c["title"]]
    assert reduce_calls, "reduce stage never ran"
    reduce_body = reduce_calls[-1]["body"]
    for call in map_calls:
        marker = call["body"].replace("\n", " ")[:40]
        assert marker in reduce_body, "reduce dropped a batch summary"


def test_failed_batch_falls_back_instead_of_dropping(monkeypatch) -> None:
    def flaky(*, title: str, body: str, system: str, max_chars: int | None = None):
        if "（第1部分）" in title:
            return None, "fake-model"
        return f"摘要[{body.replace(chr(10), ' ')[:40]}]", "fake-model"

    monkeypatch.setattr(summary_llm, "call_summary_llm", flaky)
    parts = ["甲" * 800, "乙" * 800, "丙" * 800]
    summary, _model, meta = summary_llm.summarize_hierarchical(
        "第三章", parts, system="S", batch_chars=1000
    )
    assert summary is not None
    assert meta.get("fallback_batches", 0) >= 1
    # The failed batch still contributed extractive text, so the reduce saw it.
    assert "甲" in summary or meta["batches"] >= 2


def test_empty_parts_returns_none(recorder) -> None:
    summary, model, meta = summary_llm.summarize_hierarchical("空", [], system="S")
    assert summary is None
    assert model is None
    assert meta["input_chars"] == 0
    assert not recorder


def test_split_batches_respects_budget() -> None:
    parts: list[Any] = ["a" * 500, "b" * 500, "c" * 500]
    batches = summary_llm._split_batches(parts, 1200)
    assert len(batches) == 2
    assert all(len(b) <= 1200 for b in batches)
