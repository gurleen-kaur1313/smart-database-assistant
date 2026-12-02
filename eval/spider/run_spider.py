"""Spider dev-set evaluation on the ORIGINAL Spider databases (answer to milestone-2 feedback Q2).

We do not translate Spider questions into our e-commerce schema (that would change
the benchmark and break comparability). Instead the pipeline is schema-agnostic:
for each Spider question we introspect *its own* SQLite database, build the schema
documents + FK graph for that database, retrieve, generate SQLite SQL, execute it
on that database and compare with the gold result (execution accuracy, as in the
Spider test-suite metric).

Setup: download Spider 1.0 (https://yale-lily.github.io/spider) and unzip so that
    data/spider/dev.json
    data/spider/database/<db_id>/<db_id>.sqlite
exist, then
    python -m eval.spider.run_spider --sample 100 --strategy full
    python -m eval.spider.run_spider --sample 100 --strategy rag
    python -m eval.spider.run_spider --sample 100 --generator oracle   # harness check, no API key

Sampling: 100 questions, stratified by the number of tables in the gold SQL
(seeded), spread over all dev databases. Because Spider schemas are small (~4-5
tables on average), this run checks that (a) the system generalises to unseen
schemas and (b) RAG does not *hurt* on small schemas; the scaling experiment on our
own database covers the large-schema regime.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

from eval.metrics import results_match
from eval.run_eval import OracleResponse, summarize
from sda.config import ROOT, settings
from sda.db import Database
from sda.guardrails import tables_in_sql
from sda.llm import make_client
from sda.pipeline import Pipeline, PipelineConfig, trace_to_json
from sda.retrieval import RetrievalConfig, SchemaRetriever
from sda.schema import introspect

SPIDER = ROOT / "data" / "spider"


def load_sample(spider_dir: Path, n: int, seed: int = 0) -> list[dict]:
    dev = json.loads((spider_dir / "dev.json").read_text())
    items = []
    for i, ex in enumerate(dev):
        try:
            gt = sorted(tables_in_sql(ex["query"], dialect="sqlite"))
        except Exception:
            continue
        items.append({"id": f"spider-{i}", "db_id": ex["db_id"], "question": ex["question"],
                      "gold_sql": ex["query"], "gold_tables": gt,
                      "tier": "1 table" if len(gt) == 1 else "2 tables" if len(gt) == 2 else "3+ tables",
                      "expected": "answer", "order_matters": "order by" in ex["query"].lower()})
    rng = random.Random(seed)
    by_tier = defaultdict(list)
    for it in items:
        by_tier[it["tier"]].append(it)
    out = []
    for tier, its in sorted(by_tier.items()):
        out += rng.sample(its, min(len(its), round(n * len(its) / len(items))))
    return out[:n]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spider-dir", default=str(SPIDER))
    ap.add_argument("--sample", type=int, default=100)
    ap.add_argument("--strategy", choices=["full", "rag"], default="rag")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--generator", choices=["claude", "oracle"], default="claude")
    ap.add_argument("--model", default=settings.llm_model)
    args = ap.parse_args()
    spider_dir = Path(args.spider_dir)
    items = load_sample(spider_dir, args.sample)

    if args.generator == "oracle":
        cur = {}
        generate = lambda system, messages: OracleResponse(f"<sql>{cur['sql']}</sql>")  # noqa: E731
        model = "oracle"
    else:
        generate, model, cur = make_client(args.model).complete, args.model, {}

    rcfg = RetrievalConfig(k=args.k, glossary=False)  # the glossary is specific to our e-commerce DB
    pcfg = PipelineConfig(strategy=args.strategy, retrieval=rcfg)
    embedder = None
    if args.strategy == "rag":
        from sda.embed import Embedder
        embedder = Embedder()

    scores, out_rows, cache = [], [], {}
    for it in items:
        if it["db_id"] not in cache:
            db = Database(f"sqlite:///{spider_dir / 'database' / it['db_id'] / (it['db_id'] + '.sqlite')}")
            schema = introspect(db)
            retriever = SchemaRetriever(schema, embedder) if embedder else None
            cache[it["db_id"]] = Pipeline(db, schema, retriever, generate, pcfg, glossary="")
        pipe = cache[it["db_id"]]
        cur["sql"] = it["gold_sql"]
        gold_rows = pipe.db.execute(it["gold_sql"], max_rows=100_000).rows
        trace = pipe.answer(it["question"])
        ok = trace["status"] == "answered" and results_match(gold_rows, trace["rows"], it["order_matters"])
        s = {"id": it["id"], "tier": it["tier"], "expected": "answer", "status": trace["status"],
             "correct": ok, "valid_sql": trace["status"] == "answered",
             "first_attempt_valid": trace["attempts"][0].get("validation") == "ok",
             "join_recall_first": set(it["gold_tables"]) <= set(trace["first_context_tables"]),
             **{k: trace.get(k, 0) for k in ("retries", "widened", "input_tokens", "output_tokens", "total_ms")}}
        scores.append(s)
        out_rows.append({"item": it, "score": s, "trace": trace_to_json(trace)})
        print(("OK " if ok else "XX ") + f"{it['db_id']:<24} {it['question'][:70]}", flush=True)

    name = f"spider{len(items)}__{model}__{args.strategy}"
    out = settings.results_dir / "runs"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.jsonl").write_text("\n".join(json.dumps(r, default=str) for r in out_rows))
    summary = {"run": name, "databases": len(cache), "metrics": summarize(scores, model)}
    (out / f"{name}.summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
