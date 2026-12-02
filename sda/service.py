"""Builds a ready-to-use Pipeline from settings (shared by the CLI and the web UI)."""
from __future__ import annotations

from sda.config import settings
from sda.db import Database
from sda.llm import make_client
from sda.pipeline import Pipeline, PipelineConfig
from sda.retrieval import RetrievalConfig, SchemaRetriever
from sda.schema import introspect


def build_pipeline(strategy: str = "rag", summarize: bool = True) -> Pipeline:
    db = Database(settings.database_url)
    schema = introspect(db)
    retriever = None
    if strategy == "rag":
        from sda.embed import Embedder
        retriever = SchemaRetriever(schema, Embedder())
    client = make_client()
    cfg = PipelineConfig(strategy=strategy, retrieval=RetrievalConfig(), summarize=summarize,
                         max_retries=settings.max_retries)
    return Pipeline(db, schema, retriever, client.complete, cfg)
