"""Schema retrieval: find the tables an SQL query will need.

Pipeline:  question --> score every table (dense / BM25 / hybrid, table- and
column-level documents) --> top-k *anchor* tables --> join-path completion over
the FK graph (sda.graph) --> sub-schema rendered as DDL for the prompt.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from sda.embed import BM25, Embedder
from sda.glossary import concept_tables
from sda.graph import SchemaGraph
from sda.schema import Schema, column_documents, table_document


@dataclass(frozen=True)
class RetrievalConfig:
    method: str = "hybrid"        # dense | bm25 | hybrid
    k: int = 5                    # number of anchor tables
    expansion: str = "steiner_w"  # none | fk1 | steiner | steiner_w (score-aware)
    column_docs: bool = False     # also score column-level documents (hurt at scale, see report)
    use_comments: bool = True     # include table/column comments in documents
    max_hops: int = 4
    glossary: bool = True         # add tables implied by business terms (sda.glossary) as anchors
    value_links: bool = False     # add tables whose (distinctive) stored values appear in the question
    name_match: bool = False      # add tables whose name is written out in the question ("purchase orders")

    @property
    def name(self) -> str:
        return f"{self.method}-k{self.k}-{self.expansion}" + ("" if self.column_docs else "-nocol") + \
            ("" if self.use_comments else "-nocomment") + ("-gloss" if self.glossary else "") + \
            ("-val" if self.value_links else "") + ("-name" if self.name_match else "")


@dataclass
class RetrievalResult:
    tables: list[str]
    anchors: list[str]
    added_by_graph: list[str]
    join_paths: list[list[str]] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)


class SchemaRetriever:
    def __init__(self, schema: Schema, embedder: Embedder | None, use_comments: bool = True):
        self.schema = schema
        self.graph = SchemaGraph(schema)
        self.names = list(schema.tables)
        self.embedder = embedder
        self.use_comments = use_comments
        self._score_cache: dict = {}
        self._bm25_cache: dict = {}
        table_docs = [table_document(schema.tables[n], schema, use_comments) for n in self.names]
        col_docs, self.col_owner = [], []
        for i, n in enumerate(self.names):
            for _, doc in column_documents(schema.tables[n], use_comments):
                col_docs.append(doc)
                self.col_owner.append(i)
        self.col_owner = np.array(self.col_owner)
        # BM25 over table doc + its column docs (lexical match on any attribute name or value)
        merged = [table_docs[i] + " " + " ".join(d for d, o in zip(col_docs, self.col_owner) if o == i)
                  for i in range(len(self.names))]
        self.bm25 = BM25(merged)
        self._build_value_index()
        self._build_name_index()
        if embedder is not None:
            self.table_vecs = embedder.embed_documents(table_docs)
            self.col_vecs = embedder.embed_documents(col_docs)
            embedder.save()

    # ---------------------------------------------------------------- value / name linking
    def _build_value_index(self) -> None:
        """value (lower-case) -> tables storing it. Values found in 3+ tables ("active", "pending")
        say nothing about which table is meant and are dropped, as are short and numeric values."""
        index: dict[str, set[str]] = {}
        for t in self.schema.tables.values():
            for c in t.columns:
                for v in c.values:
                    v = v.strip().lower()
                    if len(v) >= 4 and not re.fullmatch(r"[\d\W_]+", v) and len(v) <= 40:
                        index.setdefault(v, set()).add(t.name)
        self.value_index = {v: ts for v, ts in index.items() if len(ts) <= 2}

    def value_tables(self, question: str, limit: int = 2) -> list[str]:
        q = question.lower()
        hits = []
        for v, ts in self.value_index.items():
            if v in q and re.search(rf"(?<!\w){re.escape(v)}(?!\w)", q):
                hits.append((len(v), sorted(ts)))
        out: list[str] = []
        for _, ts in sorted(hits, reverse=True):  # longest values first
            for t in ts:
                if t not in out:
                    out.append(t)
        return out[:limit]

    def _build_name_index(self) -> None:
        self.name_forms: list[tuple[str, str]] = []
        for n in self.names:
            h = re.sub(r"[_\W]+", " ", n).strip().lower()
            forms = {h, h[:-1] if h.endswith("s") and not h.endswith("ss") else h + "s"}
            if h.endswith("ies"):
                forms.add(h[:-3] + "y")
            self.name_forms += [(f, n) for f in forms if len(f) >= 4]

    def name_tables(self, question: str, limit: int = 3) -> list[str]:
        """Tables written out in the question. A match inside a longer match is ignored, so
        "purchase orders" links purchase_orders but not orders."""
        q = question.lower()
        spans = []
        for form, table in self.name_forms:
            for m in re.finditer(rf"(?<!\w){re.escape(form)}(?!\w)", q):
                spans.append((m.start(), m.end(), table))
        keep = [s for s in spans if not any(o[0] <= s[0] and s[1] <= o[1] and (o[1] - o[0]) > (s[1] - s[0])
                                            for o in spans)]
        out: list[str] = []
        for _, _, t in sorted(keep):
            if t not in out:
                out.append(t)
        return out[:limit]

    # ---------------------------------------------------------------- scoring
    def dense_scores(self, question: str, column_docs: bool = True) -> np.ndarray:
        q = self.embedder.embed_query(question)
        s = self.table_vecs @ q
        if column_docs:
            col = self.col_vecs @ q
            best_col = np.full(len(self.names), -1.0)
            np.maximum.at(best_col, self.col_owner, col)
            s = np.maximum(s, best_col)
        return s

    def score(self, question: str, cfg: RetrievalConfig) -> np.ndarray:
        key = (question, cfg.method, cfg.column_docs)
        if key not in self._score_cache:
            self._score_cache[key] = self._score(question, cfg)
        return self._score_cache[key]

    def _bm25(self, question: str) -> np.ndarray:
        if question not in self._bm25_cache:
            self._bm25_cache[question] = self.bm25.scores(question)
        return self._bm25_cache[question]

    def _score(self, question: str, cfg: RetrievalConfig) -> np.ndarray:
        if cfg.method == "bm25":
            return self._bm25(question)
        dense = self.dense_scores(question, cfg.column_docs)
        if cfg.method == "dense":
            return dense
        # hybrid = reciprocal rank fusion of dense and lexical rankings
        rrf = np.zeros(len(self.names))
        for s in (dense, self._bm25(question)):
            ranks = np.empty(len(s), dtype=int)
            ranks[np.argsort(-s, kind="stable")] = np.arange(len(s))
            rrf += 1.0 / (60 + ranks)
        return rrf

    # ---------------------------------------------------------------- retrieval
    def retrieve(self, question: str, cfg: RetrievalConfig) -> RetrievalResult:
        s = self.score(question, cfg)
        order = np.argsort(-s, kind="stable")
        anchors = [self.names[i] for i in order[: cfg.k]]
        if cfg.glossary:
            anchors += [t for t in concept_tables(question, set(self.names)) if t not in anchors]
        if cfg.name_match:
            anchors += [t for t in self.name_tables(question) if t not in anchors]
        if cfg.value_links:
            anchors += [t for t in self.value_tables(question) if t not in anchors]
        scores = {self.names[i]: float(s[i]) for i in order[: max(cfg.k, 10)]}
        paths: list[list[str]] = []
        if cfg.expansion == "steiner":
            tables, paths = self.graph.steiner_tree(anchors, cfg.max_hops)
        elif cfg.expansion == "steiner_w":  # score-aware: cost of a bridge table = its relevance rank in [0,1]
            rank = np.empty(len(s))
            rank[order] = np.arange(len(s)) / max(len(s) - 1, 1)
            cost = {self.names[i]: float(rank[i]) for i in range(len(s))}
            tables, paths = self.graph.steiner_tree(anchors, cfg.max_hops, node_cost=cost)
        elif cfg.expansion == "fk1":
            tables = self.graph.expand_one_hop(set(anchors))
        else:
            tables = set(anchors)
        added = sorted(tables - set(anchors))
        ordered = anchors + added
        return RetrievalResult(ordered, anchors, added, paths, scores)
