"""Schema retrieval: find the tables an SQL query will need.

Pipeline:  question --> score every table (dense / BM25 / hybrid, table- and
column-level documents) --> top-k *anchor* tables --> join-path completion over
the FK graph (sda.graph) --> sub-schema rendered as DDL for the prompt.
"""
from __future__ import annotations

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

    @property
    def name(self) -> str:
        return f"{self.method}-k{self.k}-{self.expansion}" + ("" if self.column_docs else "-nocol") + \
            ("" if self.use_comments else "-nocomment") + ("-gloss" if self.glossary else "")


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
        if embedder is not None:
            self.table_vecs = embedder.embed_documents(table_docs)
            self.col_vecs = embedder.embed_documents(col_docs)
            embedder.save()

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
