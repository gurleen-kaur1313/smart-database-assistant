"""End-to-end question answering: retrieve -> generate -> validate -> execute -> repair.

Every call returns a trace dict (also suitable for the JSONL trajectory log) that
records retrieved tables, every SQL attempt, validation/DB errors, tokens and timings.
"""
from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, replace
from typing import Callable

from sda import prompts
from sda.config import settings
from sda.db import Database
from sda.guardrails import validate_sql
from sda.retrieval import RetrievalConfig, SchemaRetriever
from sda.schema import Schema, render_ddl

SQL_RE = re.compile(r"<sql>(.*?)</sql>", re.S | re.I)
REFUSE_RE = re.compile(r"<cannot_answer>(.*?)</cannot_answer>", re.S | re.I)
FENCE_RE = re.compile(r"```(?:sql)?\s*(.*?)```", re.S | re.I)
CLARIFY_RE = re.compile(r"<clarify>(.*?)</clarify>", re.S | re.I)
# Requests to change data. The model refuses these; widening the schema context afterwards only
# doubles the LLM calls (Milestone 3 finding), so the retry is skipped for them.
DESTRUCTIVE_RE = re.compile(
    r"\b(delete|drop|truncate|insert|update|alter|grant|revoke|remove|erase|wipe|purge|overwrite|"
    r"(?:set|change|reset)\s+(?:the\s+)?[\w ]{1,40}?\s+to\s+(?:\w+|\S)|add\s+a\s+new|create\s+(?:a\s+)?(?:new\s+)?"
    r"(?:table|user|record|row)|mark\s+.+\s+as)\b", re.I)


def is_destructive_request(question: str) -> bool:
    return bool(DESTRUCTIVE_RE.search(question))

# A generator takes (system, messages) and returns an object with .text, .input_tokens,
# .output_tokens, .latency_ms -- ClaudeClient.complete, or an oracle used to test the harness.
Generator = Callable[[str, list[dict]], object]


@dataclass
class PipelineConfig:
    strategy: str = "rag"                 # full | rag
    retrieval: RetrievalConfig = RetrievalConfig()
    max_retries: int = 2
    recover_retrieval_miss: bool = True   # widen schema context after a miss-like failure
    summarize: bool = False
    prompt_version: str = "v2"            # m3 | v2 (see sda.prompts)
    allow_clarify: bool = False           # let the model ask a clarifying question (chat UI)
    skip_widen_destructive: bool = True   # do not widen the context after refusing a data-changing request


def parse_response(text: str) -> tuple[str, str]:
    """-> (kind, payload) where kind is sql | refuse | unparseable."""
    if m := SQL_RE.search(text):
        return "sql", m.group(1).strip()
    if m := REFUSE_RE.search(text):
        return "refuse", m.group(1).strip()
    if m := CLARIFY_RE.search(text):
        return "clarify", m.group(1).strip()
    if m := FENCE_RE.search(text):
        return "sql", m.group(1).strip()
    return "unparseable", text.strip()


class Pipeline:
    def __init__(self, db: Database, schema: Schema, retriever: SchemaRetriever | None,
                 generate: Generator, cfg: PipelineConfig, glossary: str | None = None):
        self.db, self.schema, self.retriever, self.generate, self.cfg = db, schema, retriever, generate, cfg
        # glossary=None -> the business glossary of the prompt version; "" for other databases (Spider)
        self.glossary = prompts.PROMPTS[cfg.prompt_version][1] if glossary is None else glossary
        self.dialect_name = "PostgreSQL" if db.dialect == "postgres" else "SQLite"

    # ------------------------------------------------------------------ context
    def _context_tables(self, question: str, widen: int = 0) -> tuple[list[str], dict]:
        if self.cfg.strategy == "full":
            return list(self.schema.tables), {}
        rc = self.cfg.retrieval
        if widen:
            rc = replace(rc, k=rc.k + 3 * widen, expansion="steiner")
        r = self.retriever.retrieve(question, rc)
        tables = r.tables
        if widen:  # also include direct FK neighbours: the missing table is often one hop away
            tables = list(dict.fromkeys(tables + sorted(self.retriever.graph.expand_one_hop(set(tables)))))
        return tables, {"anchors": r.anchors, "added_by_graph": r.added_by_graph, "join_paths": r.join_paths}

    def _user_message(self, question: str, tables: list[str], history: list[dict] | None) -> str:
        hist = ""
        if history:
            last = history[-1]
            hist = (f"\nPrevious question: {last['question']}\nPrevious SQL:\n{last['sql']}\n"
                    "The new question may be a follow-up that modifies the previous one.\n")
        return prompts.USER_TEMPLATE.format(schema=render_ddl(self.schema.subset(tables)),
                                            glossary=self.glossary, history=hist, question=question)

    # ------------------------------------------------------------------ main loop
    def answer(self, question: str, history: list[dict] | None = None) -> dict:
        t_start = time.perf_counter()
        trace: dict = {"question": question, "strategy": self.cfg.strategy,
                       "retrieval_config": self.cfg.retrieval.name if self.cfg.strategy == "rag" else "full",
                       "attempts": [], "status": None, "widened": 0}
        t0 = time.perf_counter()
        tables, rinfo = self._context_tables(question)
        trace["retrieval_ms"] = (time.perf_counter() - t0) * 1000
        trace["context_tables"], trace["retrieval"] = tables, rinfo
        trace["first_context_tables"] = list(tables)

        today = getattr(self.db, "today", None) or (settings.today if self.db.dialect == "postgres" else "")
        system = prompts.system_prompt(self.cfg.prompt_version, self.dialect_name, today,
                                       self.cfg.allow_clarify)
        messages = [{"role": "user", "content": self._user_message(question, tables, history)}]
        retries_left = self.cfg.max_retries

        while True:
            resp = self.generate(system, messages)
            attempt = {"input_tokens": resp.input_tokens, "output_tokens": resp.output_tokens,
                       "llm_ms": resp.latency_ms, "raw": resp.text[:4000]}
            trace["attempts"].append(attempt)
            kind, payload = parse_response(resp.text)
            attempt["kind"] = kind

            if kind == "clarify":
                trace.update(status="clarify", message=payload)
                break
            if kind == "refuse":
                # Under RAG a refusal may mean "the table I need is not in my context": widen once.
                destructive = self.cfg.skip_widen_destructive and is_destructive_request(question)
                trace["destructive_request"] = destructive
                if (self.cfg.strategy == "rag" and self.cfg.recover_retrieval_miss and not destructive
                        and trace["widened"] == 0 and retries_left > 0):
                    retries_left -= 1
                    trace["widened"] += 1
                    tables, _ = self._context_tables(question, widen=1)
                    trace["context_tables"] = tables
                    messages = [{"role": "user", "content": self._user_message(question, tables, history)
                                 + "\n\n(The schema above was widened with more tables. If the question is "
                                   "still unanswerable or asks to modify data, refuse again.)"}]
                    continue
                trace.update(status="refused", message=payload)
                break

            sql = payload
            attempt["sql"] = sql
            if kind == "unparseable":
                error = "Response was not in the required <sql>...</sql> format."
            else:
                v = validate_sql(sql, self.schema, self.db.dialect)
                attempt["validation"] = v.category
                if v.is_security_block:
                    trace.update(status="blocked", message=v.message, sql=sql)
                    break
                error = None if v.ok else v.message
                if error is None:
                    try:
                        res = self.db.execute(sql)
                        attempt["db_ms"] = res.elapsed_ms
                        trace.update(status="answered", sql=sql, columns=res.columns,
                                     rows=res.rows, truncated=res.truncated, row_count=len(res.rows))
                        break
                    except Exception as e:  # DB error -> feed back for repair
                        error = str(e).strip().splitlines()[0]
                        attempt["db_error"] = error
                else:
                    attempt["validation_error"] = error

            if retries_left <= 0:
                trace.update(status="failed", message=error, sql=sql)
                break
            retries_left -= 1
            # unknown table/column under RAG is the classic retrieval-miss symptom: widen the context
            if (self.cfg.strategy == "rag" and self.cfg.recover_retrieval_miss and trace["widened"] == 0
                    and attempt.get("validation") in ("unknown_table", "unknown_column")):
                trace["widened"] += 1
                tables, _ = self._context_tables(question, widen=1)
                trace["context_tables"] = tables
                messages = [{"role": "user", "content": self._user_message(question, tables, history)}]
            messages = messages + [{"role": "assistant", "content": resp.text},
                                   {"role": "user", "content": prompts.REPAIR_TEMPLATE.format(sql=sql, error=error)}]

        trace["retries"] = len(trace["attempts"]) - 1
        trace["input_tokens"] = sum(a["input_tokens"] for a in trace["attempts"])
        trace["output_tokens"] = sum(a["output_tokens"] for a in trace["attempts"])
        trace["total_ms"] = (time.perf_counter() - t_start) * 1000
        if self.cfg.summarize and trace["status"] == "answered":
            trace["summary"] = self.summarize(question, trace)
        return trace

    def summarize(self, question: str, trace: dict) -> str:
        preview = [trace["columns"]] + [list(map(str, r)) for r in trace["rows"][:20]]
        msg = f"Question: {question}\nResult ({trace['row_count']} rows, first 20 shown):\n{preview}"
        return self.generate(prompts.SUMMARY_SYSTEM, [{"role": "user", "content": msg}]).text.strip()


def trace_to_json(trace: dict) -> dict:
    out = dict(trace)
    if "rows" in out:
        out["rows"] = [[str(v) if v is not None else None for v in r] for r in out["rows"][:50]]
    return out


__all__ = ["Pipeline", "PipelineConfig", "parse_response", "trace_to_json", "asdict", "is_destructive_request"]
