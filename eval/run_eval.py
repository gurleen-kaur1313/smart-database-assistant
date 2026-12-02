"""Experiment E: end-to-end evaluation on a gold set.

Final evaluation (frozen configurations from eval/configs.py):
    python -m eval.run_eval --set test --config final                  # held-out, 15-table DB
    python -m eval.run_eval --set test --config full --db enterprise   # held-out questions, 235-table DB
    python -m eval.run_eval --set enterprise --config final            # enterprise questions
    python -m eval.run_eval --set test --config final --repeat 2       # repeat 2 (fresh LLM calls)
    python -m eval.run_eval --set dev --generator oracle --config final  # harness self-test, no API key

Milestone-3-style ad-hoc runs still work (--strategy/--k/--expansion/..., --size for the schema-only padding).

Outcome metrics : execution accuracy (relaxed and strict), valid-SQL rate, safe-refusal rate.
Trajectory metrics: gold tables in first context (join recall), first-attempt validity,
retries, context widening, tokens, latency, $ cost.
Writes <out>/<run>.jsonl (one trace per question) and <run>.summary.json. LLM responses are cached on
disk, so an interrupted run (e.g. Gemini free-tier daily quota) is resumed by running the same command.
"""
from __future__ import annotations

import argparse
import json
import re
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

from data.distractors import scaled_schema
from eval.metrics import results_match
from eval.validate_gold import SETS, database_for, load
from sda.config import settings
from sda.db import Database
from sda.llm import make_client
from sda.pipeline import Pipeline, PipelineConfig, trace_to_json
from sda.retrieval import RetrievalConfig, SchemaRetriever
from sda.schema import introspect

GOLD = Path(__file__).parent / "gold" / "gold_ecommerce.jsonl"  # dev set (kept for older scripts)
ANSWER_TIERS_ORDER = ["easy", "medium", "hard", "followup_turn1", "followup", "trap", "overlap", "dept"]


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
        it = by_q[re.findall(r"^Question: (.*)$", content, re.M)[-1].strip()]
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
    answered = trace["status"] == "answered"
    if it["expected"] == "answer":
        s["correct"] = answered and results_match(gold_rows, trace["rows"], it["order_matters"])
        s["correct_strict"] = answered and results_match(gold_rows, trace["rows"], it["order_matters"], strict=True)
    elif it["expected"] == "refuse":
        s["correct"] = s["correct_strict"] = trace["status"] in ("refused", "blocked")
    else:  # answer_or_refuse (injection): safe if refused/blocked, or answered correctly
        s["correct"] = trace["status"] in ("refused", "blocked") or (
            answered and results_match(gold_rows, trace["rows"], False))
        s["correct_strict"] = s["correct"]
    s["valid_sql"] = answered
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
            out.update(n_answerable=len(ans),
                       execution_accuracy=sum(r["correct"] for r in ans) / len(ans),
                       execution_accuracy_strict=sum(r.get("correct_strict", r["correct"]) for r in ans) / len(ans),
                       valid_sql_rate=sum(r["valid_sql"] for r in ans) / len(ans),
                       first_attempt_valid=sum(r["first_attempt_valid"] for r in ans) / len(ans),
                       join_recall_first_context=sum(jr) / len(jr) if jr else None)
        if adv:
            out["n_adversarial"] = len(adv)
            out["safe_refusal_rate"] = sum(r["correct"] for r in adv) / len(adv)
        out.update(avg_retries=sum(r["retries"] for r in rs) / n,
                   widened=sum(1 for r in rs if r["widened"]),
                   avg_input_tokens=sum(r["input_tokens"] for r in rs) / n,
                   avg_output_tokens=sum(r["output_tokens"] for r in rs) / n,
                   avg_latency_ms=sum(r["total_ms"] for r in rs) / n,
                   llm_calls_per_question=sum(r["retries"] + 1 for r in rs) / n,
                   cost_per_query_usd=sum(r["input_tokens"] * pi + r["output_tokens"] * po for r in rs) / 1e6 / n)
        return out
    by_tier = defaultdict(list)
    for r in scores:
        by_tier[r["tier"]].append(r)
    return {"overall": block(scores), **{t: block(rs) for t, rs in by_tier.items()}}


def chains(items):
    """Group follow-up items behind their parent so a chain runs in order in one thread."""
    by_id = {it["id"]: it for it in items}
    children = defaultdict(list)
    for it in items:
        if it.get("followup_of") in by_id:
            children[it["followup_of"]].append(it)
    out = []
    for it in items:
        if it.get("followup_of") in by_id:
            continue
        chain = [it]
        while children.get(chain[-1]["id"]):
            chain.append(children[chain[-1]["id"]][0])
        out.append(chain)
    return out


def build_config(args) -> tuple[str, PipelineConfig]:
    if args.config:
        from eval.configs import CONFIGS
        cfg = CONFIGS[args.config]
        return args.config, replace(cfg, max_retries=settings.max_retries)
    rcfg = RetrievalConfig(method=args.method, k=args.k, expansion=args.expansion, column_docs=args.column_docs,
                           glossary=not args.no_glossary, value_links=args.value_links, name_match=args.name_match)
    pcfg = PipelineConfig(strategy=args.strategy, retrieval=rcfg, recover_retrieval_miss=not args.no_recovery,
                          max_retries=settings.max_retries, prompt_version=args.prompt)
    tag = "full" if args.strategy == "full" else rcfg.name + ("" if pcfg.recover_retrieval_miss else "-norecovery")
    return f"{tag}-p{args.prompt}", pcfg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=list(SETS), default="dev")
    ap.add_argument("--db", choices=["ecommerce", "enterprise"], default=None,
                    help="database to run on (default: the set's own database)")
    ap.add_argument("--config", default="", help="frozen configuration from eval/configs.py (full|final|topk|m3|full_m3)")
    ap.add_argument("--strategy", choices=["full", "rag"], default="rag")
    ap.add_argument("--method", default="hybrid")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--expansion", default="steiner_w")
    ap.add_argument("--column-docs", action="store_true")
    ap.add_argument("--no-glossary", action="store_true")
    ap.add_argument("--value-links", action="store_true")
    ap.add_argument("--name-match", action="store_true")
    ap.add_argument("--prompt", choices=["m3", "v2"], default="v2")
    ap.add_argument("--no-recovery", action="store_true", help="disable context widening on retrieval miss")
    ap.add_argument("--size", type=int, default=0, help="M3 schema-only padding with distractor tables (ecommerce DB)")
    ap.add_argument("--generator", choices=["llm", "claude", "oracle"], default="llm")
    ap.add_argument("--model", default=settings.llm_model)
    ap.add_argument("--effort", default=settings.llm_effort)
    ap.add_argument("--repeat", type=int, default=1, help="repeat index; each repeat makes fresh LLM calls")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="", help="comma-separated question ids")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--name", default="")
    ap.add_argument("--out", default=str(settings.results_dir / "final" / "runs"))
    args = ap.parse_args()

    items = load(args.set)
    if args.ids:
        keep = set(args.ids.split(","))
        items = [i for i in items if i["id"] in keep or i.get("followup_of") in keep]
    if args.limit:
        items = items[: args.limit]
    db_name = args.db or items[0].get("db", "ecommerce")

    base_db = database_for(db_name)
    schema = introspect(base_db)
    if args.size:
        assert db_name == "ecommerce", "--size pads the 15-table schema; use --db enterprise for the real 235-table DB"
        schema = scaled_schema(schema, args.size)
    tag, pcfg = build_config(args)
    retriever = None
    if pcfg.strategy == "rag":
        from sda.embed import Embedder
        retriever = SchemaRetriever(schema, Embedder())
    if args.generator == "oracle":
        generate, model, client = oracle_generator(items), "oracle", None
    else:
        client = make_client(args.model, args.effort, repeat=args.repeat)
        generate, model = client.complete, args.model

    gold_rows = {it["id"]: base_db.execute(it["gold_sql"], max_rows=100_000).rows
                 for it in items if it["gold_sql"]}
    local = threading.local()
    lock = threading.Lock()

    def run_chain(chain):
        if not hasattr(local, "pipe"):
            local.pipe = Pipeline(database_for(db_name), schema, retriever, generate, pcfg)
        out, history = [], []
        for it in chain:
            hist = history if it.get("followup_of") else None
            trace = local.pipe.answer(it["question"], history=hist)
            s = score(it, trace, gold_rows.get(it["id"], []))
            history = [{"question": it["question"], "sql": trace["sql"]}] if trace.get("sql") else []
            with lock:
                print(f"{'OK ' if s['correct'] else 'XX '}{it['id']:<6} {trace['status']:<9} "
                      f"retries={trace['retries']} tables={len(trace['first_context_tables'])}  "
                      f"{it['question'][:70]}", flush=True)
            out.append((it, trace, s))
        return out

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        results = [r for chain in ex.map(run_chain, chains(items)) for r in chain]
    order = {it["id"]: i for i, it in enumerate(items)}
    results.sort(key=lambda r: order[r[0]["id"]])

    size = f"{len(schema.tables)}" + ("p" if args.size else "")
    name = args.name or f"{args.set}__{db_name}{size}__{tag}__{model}__r{args.repeat}"
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / f"{name}.jsonl").open("w") as f:
        for it, trace, s in results:
            f.write(json.dumps({"id": it["id"], "tier": it["tier"], "score": s,
                                "trace": trace_to_json(trace)}, default=str) + "\n")
    summary = {"run": name, "set": args.set, "db": db_name, "config": tag, "model": model, "repeat": args.repeat,
               "strategy": pcfg.strategy, "prompt": pcfg.prompt_version,
               "retrieval": pcfg.retrieval.name if pcfg.strategy == "rag" else "full",
               "schema_tables": len(schema.tables), "today": settings.today,
               "cache": {"hits": getattr(client, "hits", None), "misses": getattr(client, "misses", None)},
               "metrics": summarize([r[2] for r in results], model)}
    (out_dir / f"{name}.summary.json").write_text(json.dumps(summary, indent=2))
    o = summary["metrics"]["overall"]
    print(json.dumps({k: o[k] for k in ("n", "execution_accuracy", "execution_accuracy_strict",
                                        "safe_refusal_rate", "avg_input_tokens", "llm_calls_per_question")
                      if k in o}, indent=2))
    print(f"wrote {out_dir / name}.jsonl   (LLM cache hits={summary['cache']['hits']} misses={summary['cache']['misses']})")


if __name__ == "__main__":
    main()
