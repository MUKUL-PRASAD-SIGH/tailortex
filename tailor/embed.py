"""Semantic similarity, free and local.

Uses a small sentence-embedding model (all-MiniLM-L6-v2, ~90 MB, runs on CPU via
ONNX - no GPU, no API, no cost). If the model can't be loaded (no internet on first
run, package missing), falls back to TF-IDF cosine similarity so the app still works.
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter
from functools import lru_cache

MODEL_NAME = os.getenv("EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2")


@lru_cache(maxsize=1)
def _load_model():
    if os.getenv("DISABLE_EMBEDDINGS"):
        return None
    try:
        from fastembed import TextEmbedding
        return TextEmbedding(MODEL_NAME, cache_dir=os.getenv("EMBED_CACHE"))
    except Exception:
        return None


def backend() -> str:
    return "embeddings" if _load_model() else "tfidf"


def _tok(t: str) -> list[str]:
    return re.findall(r"[a-z0-9+#]+", t.lower())


def _tfidf_vectors(texts: list[str]) -> list[dict]:
    docs = [Counter(_tok(t)) for t in texts]
    df = Counter(w for d in docs for w in d)
    n = len(docs)
    vecs = []
    for d in docs:
        v = {w: (1 + math.log(c)) * math.log((1 + n) / (1 + df[w]) + 1) for w, c in d.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({w: x / norm for w, x in v.items()})
    return vecs


def similarity_matrix(queries: list[str], targets: list[str]) -> list[list[float]]:
    """cosine(query_i, target_j) for all pairs, values roughly in [0, 1]."""
    if not queries or not targets:
        return [[0.0] * len(targets) for _ in queries]
    model = _load_model()
    if model is not None:
        vecs = [list(map(float, v)) for v in model.embed(queries + targets)]
        def unit(v):
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            return [x / n for x in v]
        vecs = [unit(v) for v in vecs]
        q, t = vecs[:len(queries)], vecs[len(queries):]
        return [[max(0.0, sum(a * b for a, b in zip(qi, tj))) for tj in t] for qi in q]
    vecs = _tfidf_vectors(queries + targets)
    q, t = vecs[:len(queries)], vecs[len(queries):]
    return [[sum(x * tj.get(w, 0.0) for w, x in qi.items()) for tj in t] for qi in q]
