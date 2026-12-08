"""Deterministic mock embeddings for CI / machines without GPU.

NOT for production quality. Replace with TEI + BGE-M3 on 4090.

  python embedding_service/mock_server.py
  # listens :8089
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field
import uvicorn

DIM = 1024
app = FastAPI(title="BookGraph Mock Embeddings")


def _embed_one(text: str) -> list[float]:
    h = hashlib.sha256((text or "").encode("utf-8")).digest()
    vals: list[float] = []
    seed = h
    while len(vals) < DIM:
        seed = hashlib.sha256(seed).digest()
        for b in seed:
            vals.append((b / 255.0) * 2 - 1)
            if len(vals) >= DIM:
                break
    # L2 normalize
    norm = math.sqrt(sum(v * v for v in vals)) or 1.0
    return [v / norm for v in vals]


class EmbIn(BaseModel):
    model: str | None = None
    input: str | list[str]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "model": "mock-hash-1024"}


@app.get("/v1/models")
def models() -> dict[str, Any]:
    return {"data": [{"id": "BAAI/bge-m3", "object": "model"}]}


@app.post("/v1/embeddings")
def embeddings(body: EmbIn) -> dict[str, Any]:
    inputs = body.input if isinstance(body.input, list) else [body.input]
    data = [
        {"object": "embedding", "index": i, "embedding": _embed_one(t)}
        for i, t in enumerate(inputs)
    ]
    return {"object": "list", "data": data, "model": body.model or "mock"}


class TeiEmbedIn(BaseModel):
    inputs: str | list[str] | None = None
    input: str | list[str] | None = None


@app.post("/embed")
def embed_tei(payload: TeiEmbedIn) -> list[list[float]]:
    raw = payload.inputs if payload.inputs is not None else payload.input
    inputs = raw or []
    if isinstance(inputs, str):
        inputs = [inputs]
    return [_embed_one(t) for t in inputs]


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8089)
