"""Lightweight contract checks for P0 response shape (no live server required)."""

from backend.core.response import fail, ok


def test_ok_envelope():
    body = ok({"pong": True})
    assert body["code"] == 0
    assert body["message"] == "ok"
    assert body["data"]["pong"] is True


def test_fail_envelope():
    body = fail("boom", code=1)
    assert body["code"] == 1
    assert body["message"] == "boom"
