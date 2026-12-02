"""Read-only database access for Postgres (Supabase) and SQLite (Spider databases).

Defence in depth: SQL is validated by sda.guardrails *before* it gets here, but
execution also happens inside a READ ONLY transaction with a statement timeout,
and in production should use a read-only role (data/readonly_role.sql).
"""
from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

import psycopg2

from sda.config import settings


_CLOCK = re.compile(r"\b(CURRENT_DATE|CURRENT_TIMESTAMP|LOCALTIMESTAMP|NOW\s*\(\s*\))", re.I)
_QUOTED = re.compile(r"('(?:[^']|'')*')")


def pin_today(sql: str, today: str | None) -> str:
    """Replace the Postgres clock (CURRENT_DATE, NOW(), ...) by a fixed reference date.

    Applied at execution time to gold *and* predicted SQL, so relative-date questions are
    reproducible. String literals are left untouched.
    """
    if not today:
        return sql
    def repl(m):
        return f"DATE '{today}'" if m.group(1).upper() == "CURRENT_DATE" else f"TIMESTAMP '{today} 00:00:00'"
    parts = _QUOTED.split(sql)
    return "".join(p if i % 2 else _CLOCK.sub(repl, p) for i, p in enumerate(parts))


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]
    truncated: bool
    elapsed_ms: float


class Database:
    def __init__(self, url: str | None = None, today: str | None = None):
        self.url = url or settings.database_url
        self.dialect = "sqlite" if self.url.startswith("sqlite") else "postgres"
        self.today = (today if today is not None else settings.today) if self.dialect == "postgres" else None
        self._conn = None

    # -- connection -------------------------------------------------------
    def connect(self):
        if self._conn is None:
            if self.dialect == "sqlite":
                path = self.url.split("sqlite:///", 1)[1]
                self._conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
                self._conn.text_factory = lambda b: b.decode(errors="replace")
            else:
                schema = settings.db_schema
                opts = {} if schema == "public" else {"options": f"-c search_path={schema}"}
                self._conn = psycopg2.connect(self.url, **opts)
                self._conn.set_session(readonly=True, autocommit=False)
        return self._conn

    def close(self):
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # -- execution --------------------------------------------------------
    def execute(self, sql: str, max_rows: int | None = None, timeout_ms: int | None = None) -> QueryResult:
        max_rows = max_rows or settings.max_rows
        timeout_ms = timeout_ms or settings.statement_timeout_ms
        conn = self.connect()
        t0 = time.perf_counter()
        if self.dialect == "sqlite":
            deadline = t0 + timeout_ms / 1000
            conn.set_progress_handler(lambda: int(time.perf_counter() > deadline), 10_000)
            try:
                cur = conn.execute(sql)
                rows = cur.fetchmany(max_rows + 1)
                cols = [d[0] for d in cur.description or []]
            finally:
                conn.set_progress_handler(None, 0)
        else:
            try:
                with conn.cursor() as cur:
                    cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
                    cur.execute(pin_today(sql, self.today))
                    cols = [d[0] for d in cur.description or []]
                    rows = cur.fetchmany(max_rows + 1)
            finally:
                conn.rollback()  # never keep anything; also clears aborted transactions
        elapsed = (time.perf_counter() - t0) * 1000
        return QueryResult(cols, [tuple(r) for r in rows[:max_rows]], len(rows) > max_rows, elapsed)
