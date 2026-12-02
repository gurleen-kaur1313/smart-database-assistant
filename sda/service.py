"""Builds a ready-to-use Pipeline from settings (shared by the CLI and the web UI).

The UI runs the frozen final configuration (eval/configs.py) with two interactive additions that the
benchmark runs leave off: a one-line natural-language summary and clarifying questions for ambiguous terms.
"""
from __future__ import annotations

from dataclasses import replace

from sda.config import settings
from sda.db import Database
from sda.llm import make_client
from sda.pipeline import Pipeline
from sda.retrieval import SchemaRetriever
from sda.schema import introspect


def build_pipeline(strategy: str = "rag", summarize: bool = True, allow_clarify: bool = True,
                   database_url: str | None = None) -> Pipeline:
    from eval.configs import CONFIGS

    db = Database(database_url or settings.database_url)
    schema = introspect(db)
    retriever = None
    if strategy == "rag":
        from sda.embed import Embedder
        retriever = SchemaRetriever(schema, Embedder())
    cfg = replace(CONFIGS["final" if strategy == "rag" else "full"], summarize=summarize,
                  allow_clarify=allow_clarify, max_retries=settings.max_retries)
    return Pipeline(db, schema, retriever, make_client(cache=False).complete, cfg)


def with_clarification(question: str, previous: tuple[str, dict] | None) -> str:
    """If the assistant just asked a clarifying question, merge the user's reply into the original question."""
    if previous and previous[1].get("status") == "clarify":
        return f"{previous[0]} (Clarification from the user: {question})"
    return question
