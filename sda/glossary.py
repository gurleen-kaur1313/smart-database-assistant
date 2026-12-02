"""Business glossary: concepts that imply tables without naming them.

Failure analysis of retrieval showed most misses are *implicit* concepts:
"revenue", "spent", "bought" all require order_items + orders, yet no table or
column is called "revenue", so neither BM25 nor embeddings rank those tables
highly once the schema grows. The glossary maps such terms to the tables that
define them; the matched tables are added as extra retrieval anchors.
(The textual definitions are also given to the LLM, see sda.prompts.GLOSSARY.)
"""
from __future__ import annotations

import re

CONCEPT_TABLES: list[tuple[re.Pattern, list[str]]] = [
    (re.compile(r"\b(revenue|sales (amount|value)|spent|spend|order value|turnover)\b", re.I),
     ["order_items", "orders"]),
    (re.compile(r"\b(bought|buy|purchased|sold|units sold|sold items|items sold)\b", re.I),
     ["order_items", "orders"]),
    (re.compile(r"\b(active customers?)\b", re.I), ["customers", "orders"]),
    (re.compile(r"\b(top-level categor\w*|parent categor\w*)\b", re.I), ["categories"]),
]


def concept_tables(question: str, available: set[str]) -> list[str]:
    out: list[str] = []
    for pattern, tables in CONCEPT_TABLES:
        if pattern.search(question):
            out += [t for t in tables if t in available and t not in out]
    return out
