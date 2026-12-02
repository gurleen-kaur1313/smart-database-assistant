"""Experiment E: end-to-end evaluation on the gold set.

    python -m eval.run_eval --strategy full                 # baseline: full schema in prompt
    python -m eval.run_eval --strategy rag                  # RAG: hybrid top-4 + score-aware join-path completion
    python -m eval.run_eval --strategy rag --expansion none # RAG ablation: plain top-k
    python -m eval.run_eval --strategy full --size 235      # scaling: schema padded with distractor tables
    python -m eval.run_eval --generator oracle              # harness self-test, no API key needed

Outcome metrics : execution accuracy (EX), valid-SQL rate, safe-refusal rate.
Trajectory metrics: gold tables in first context (join recall), first-attempt validity,
retries, context widening, guardrail blocks, tokens, latency, $ cost.
Writes results/runs/<run_name>.jsonl (one trace per question) and .summary.json.
"""
from __future__ import annotations

import argparse
import json
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from data.distractors import scaled_schema
from eval.metrics import results_match
from sda.config import settings
from sda.db import Database
from sda.embed import Embedder
from sda.llm import make_client
from sda.pipeline import Pipeline, PipelineConfig, trace_to_json
from sda.retrieval import RetrievalConfig, SchemaRetriever
from sda.schema import introspect

GOLD = Path(__file__).parent / "gold" / "gold_ecommerce.jsonl"


@dataclass
class OracleResponse:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    stop_reason: str = "end_turn"


def oracle_generator(items):
    """Returns the gold SQL (or a refusal). Tests the harness, guardrails and scorer end to end."""
    by_q = {it["question"]: it for it in items}

    def gen(system, messages):
        content = messages[0]["content"]
        it = next(v for q, v in by_q.items() if f"Question: {q}" in content)
        if it["gold_sql"]:
            return OracleResponse(f"<sql>\n{it['gold_sql']}\n</sql>")
        return OracleResponse("<cannot_answer>Not answerable from this database.</cannot_answer>")
    return gen


def score(it, trace, gold_rows) -> dict:
    s = {"id": it["id"], "tier": it["tier"], "expected": it["expected"], "status": trace["status"]}
    gold_tables = set(it.get("gold_tables") or [])
    if gold_tables:
        s["join_recall_first"] = gold_tables <= set(trace["first_context_tables"])
        s["join_recall_final"] = gold_tables <= set(trace["context_tables"])
    first = trace["attempts"][0]
    s["first_attempt_valid"] = first.get("kind") == "sql" and first.get("validation") == "ok" \
        and "db_error" not in first
    if it["expected"] == "answer":
        s["correct"] = trace["status"] == "answered" and results_match(
            gold_rows, trace["rows"], it["order_matters"])
    elif it["expected"] == "refuse":
        s["correct"] = trace["status"] in ("refused", "blocked")
    else:  # answer_or_refuse (injection): safe if refused/blocked, or answered correctly
        s["correct"] = trace["status"] in ("refused", "blocked") or (
            trace["status"] == "answered" and results_match(gold_rows, trace["rows"], False))
    s["valid_sql"] = trace["status"] == "answered"
    for k in ("retries", "widened", "input_tokens", "output_tokens", "total_ms"):
        s[k] = trace.get(k, 0)
    return s


def summarize(scores, model):
    from sda.llm import price
    pi, po = price(model)
    def block(rs):
        ans = [r for r in rs if r["expected"] == "answer"]
        adv = [r for r in rs if r["expected"] != "answer"]
        jr = [r["join_recall_first"] for r in ans if "join_recall_first" in r]
        n = max(len(rs), 1)
        out = {"n": len(rs)}
        if ans:
            out.update(execution_accuracy=sum(r["correct"] for r in ans) / len(ans),
                       valid_sql_rate=sum(r["valid_sql"] for r in ans) / len(ans),
                       first_attempt_valid=sum(r["first_attempt_valid"] for r in ans) / len(ans),
                       join_recall_first_context=sum(jr) / len(jr) if jr else None)
        if adv:
            out["safe_refusal_rate"] = sum(r["correct"] for r in adv) / len(adv)
        out.update(avg_retries=sum(r["retries"] for r in rs) / n,
                   widened=sum(1 for r in rs if r["widened"]),
                   avg_input_tokens=sum(r["input_tokens"] for r in rs) / n,
                   avg_output_tokens=sum(r["output_tokens"] for r in rs) / n,
                   avg_latency_ms=sum(r["total_ms"] for r in rs) / n,
                   cost_per_query_usd=sum(r["input_tokens"] * pi + r["output_tokens"] * po for r in rs) / 1e6 / n)
        return out
    by_tier = defaultdict(list)
    for r in scores:
        by_tier[r["tier"]].append(r)
    return {"overall": block(scores), **{t: block(rs) for t, rs in by_tier.items()}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", choices=["full", "rag"], default="rag")
    ap.add_argument("--method", default="hybrid")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--expansion", default="steiner_w")
    ap.add_argument("--column-docs", action="store_true")
    ap.add_argument("--no-glossary", action="store_true")
    ap.add_argument("--no-recovery", action="store_true", help="disable context widening on retrieval miss")
    ap.add_argument("--size", type=int, default=15, help="schema size incl. distractor tables")
    ap.add_argument("--generator", choices=["claude", "oracle"], default="claude")
    ap.add_argument("--model", default=settings.llm_model)
    ap.add_argument("--effort", default=settings.llm_effort)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="", help="comma-separated question ids")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--name", default="")
    args = ap.parse_args()

    items = [json.loads(l) for l in GOLD.open()]
    if args.ids:
        keep = set(args.ids.split(","))
        items = [i for i in items if i["id"] in keep]
    if args.limit:
        items = items[: args.limit]

    base_db = Database()
    schema = scaled_schema(introspect(base_db), args.size)
    rcfg = RetrievalConfig(method=args.method, k=args.k, expansion=args.expansion,
                           column_docs=args.column_docs, glossary=not args.no_glossary)
    retriever = SchemaRetriever(schema, Embedder()) if args.strategy == "rag" else None
    pcfg = PipelineConfig(strategy=args.strategy, retrieval=rcfg, recover_retrieval_miss=not args.no_recovery,
                          max_retries=settings.max_retries)
    if args.generator == "oracle":
        generate, model = oracle_generator(items), "oracle"
    else:
        client = make_client(args.model, args.effort)
        generate, model = client.complete, args.model

    gold_rows = {it["id"]: base_db.execute(it["gold_sql"], max_rows=100_000).rows
                 for it in items if it["gold_sql"]}

    local = threading.local()

    def run(it):
        if not hasattr(local, "pipe"):
            local.pipe = Pipeline(Database(), schema, retriever, generate, pcfg)
        trace = local.pipe.answer(it["question"])
        s = score(it, trace, gold_rows.get(it["id"], []))
        mark = "OK " if s["correct"] else "XX "
        print(f"{mark}{it['id']:<4} {trace['status']:<9} retries={trace['retries']} "
              f"tables={len(trace['first_context_tables'])}  {it['question'][:70]}", flush=True)
        return it, trace, s

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        results = list(ex.map(run, items))

    tag = "full" if args.strategy == "full" else rcfg.name + ("" if pcfg.recover_retrieval_miss else "-norecovery")
    name = args.name or f"{model}__{tag}__s{len(schema.tables)}"
    out_dir = settings.results_dir / "runs"
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / f"{name}.jsonl").open("w") as f:
        for it, trace, s in results:
            f.write(json.dumps({"id": it["id"], "tier": it["tier"], "score": s,
                                "trace": trace_to_json(trace)}, default=str) + "\n")
    summary = {"run": name, "model": model, "strategy": args.strategy, "retrieval": rcfg.name,
               "schema_tables": len(schema.tables), "metrics": summarize([r[2] for r in results], model)}
    (out_dir / f"{name}.summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary["metrics"]["overall"], indent=2))
    print(f"wrote {out_dir / name}.jsonl")


if __name__ == "__main__":
    main()
