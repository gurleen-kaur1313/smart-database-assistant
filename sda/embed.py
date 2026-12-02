"""Text embeddings (local, no API key needed) and a small BM25 implementation."""
from __future__ import annotations

import hashlib
import math
import re
import threading
from collections import Counter
from pathlib import Path

import numpy as np

from sda.config import settings


class Embedder:
    """Dense embeddings via fastembed (ONNX). Default model: BAAI/bge-small-en-v1.5 (384-d).

    Document vectors are cached on disk keyed by text hash so re-running
    experiments does not re-embed unchanged schema documents.
    """

    def __init__(self, model_name: str | None = None):
        from fastembed import TextEmbedding

        self.model_name = model_name or settings.embed_model
        self.model = TextEmbedding(self.model_name)
        safe_model_name = re.sub(r"\W", "_", self.model_name)
        self.cache_path = Path(settings.cache_dir) / f"emb_{safe_model_name}.npz"
        self._cache: dict[str, np.ndarray] = {}
        if self.cache_path.exists():
            with np.load(self.cache_path) as z:
                self._cache = {k: z[k] for k in z.files}
        self._dirty = False
        self._qcache: dict[str, np.ndarray] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.sha1(text.encode()).hexdigest()

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        missing = [t for t in dict.fromkeys(texts) if self._key(t) not in self._cache]
        if missing:
            for t, v in zip(missing, self.model.passage_embed(missing)):
                self._cache[self._key(t)] = np.asarray(v, dtype=np.float32)
            self._dirty = True
        return _normalize(np.stack([self._cache[self._key(t)] for t in texts]))

    def embed_query(self, text: str) -> np.ndarray:
        with self._lock:  # eval harness calls this from several threads
            if text not in self._qcache:
                v = np.asarray(next(iter(self.model.query_embed([text]))), dtype=np.float32)
                self._qcache[text] = _normalize(v[None])[0]
            return self._qcache[text]

    def save(self):
        if self._dirty:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            np.savez(self.cache_path, **self._cache)
            self._dirty = False


def _normalize(m: np.ndarray) -> np.ndarray:
    return m / np.clip(np.linalg.norm(m, axis=-1, keepdims=True), 1e-9, None)


_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = set("a an the of in on for to by and or is are was were what which who how many much "
            "show me list give with from per each all our we did do does at as be that this it".split())


def tokenize(text: str) -> list[str]:
    toks = [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]
    # crude stemming so "orders"/"order", "suppliers"/"supplier" match
    return [t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t for t in toks]


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.docs = [tokenize(d) for d in docs]
        self.k1, self.b = k1, b
        self.avgdl = sum(map(len, self.docs)) / max(len(self.docs), 1)
        df = Counter(t for d in self.docs for t in set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(d) for d in self.docs]

    def scores(self, query: str) -> np.ndarray:
        q = tokenize(query)
        out = np.zeros(len(self.docs))
        for i, (tf, d) in enumerate(zip(self.tf, self.docs)):
            denom_base = self.k1 * (1 - self.b + self.b * len(d) / self.avgdl)
            out[i] = sum(self.idf.get(t, 0) * tf[t] * (self.k1 + 1) / (tf[t] + denom_base) for t in q if t in tf)
        return out
