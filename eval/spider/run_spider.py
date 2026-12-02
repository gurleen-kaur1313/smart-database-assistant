"""Spider 1.0 evaluation on the ORIGINAL Spider databases, scored with the OFFICIAL Spider metric.

We do not translate Spider questions into our e-commerce schema (that would change the benchmark and
break comparability). The pipeline is schema-agnostic: for each question it introspects that question's
own SQLite database, builds the schema documents + FK graph, retrieves, generates SQLite SQL and runs it.

Splits
  dev   1,034 questions / 20 databases. Scored with official execution accuracy (EX) and, when the
        distilled test-suite databases are present, official TEST-SUITE accuracy (TS), Spider's
        leaderboard metric.
  test  2,147 questions / 40 databases never used by us for anything else. This is the held-out
        benchmark result. Scored with official EX on the released test databases.

Sampling: --sample N draws N questions stratified by Spider's official hardness (easy/medium/hard/extra),
seeded, so results are reported per hardness level as in the literature. --sample 0 runs the whole split.

Setup (once): download Spider 1.0 (https://yale-lily.github.io/spider) into $SDA_SPIDER_DIR
(default data/spider): dev.json, test.json, tables.json, test_tables.json, database/, test_database/,
and optionally the test-suite databases into testsuite_database/ (see README).

    python -m eval.spider.run_spider --split dev  --sample 200 --config final
    python -m eval.spider.run_spider --split test --sample 300 --config full
    python -m eval.spider.run_spider --split dev  --sample 200 --generator oracle   # harness check, no API key

Configurations (same frozen retrieval as eval/configs.py, minus the e-commerce glossary):
  full   complete schema in the prompt          final  RAG with the frozen final retrieval
Both use the database-agnostic prompt (sda.prompts.SYSTEM_GENERIC).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import random
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from eval.configs import FINAL_RETRIEVAL, M3_RETRIEVAL
from eval.metrics import results_match
from eval.run_eval import OracleResponse
from eval.spider.official_eval import exec_match, hardness, run_official
from sda.config import settings
from sda.db import Database
from sda.guardrails import tables_in_sql
from sda.llm import make_client
from sda.pipeline import Pipeline, PipelineConfig, trace_to_json
from sda.retrieval import SchemaRetriever
from sda.schema import introspect

LEVELS = ["easy", "medium", "hard", "extra"]
SPLITS = {"dev": ("dev.json", "database", "tables.json"),
          "test": ("test.json", "test_database", "test_tables.json")}


def spider_paths(split: str, spider_dir: Path):
    qfile, dbdir, tfile = SPLITS[split]
    return spider_dir / qfile, spider_dir / dbdir, spider_dir / tfile


def db_path(db_dir: Path, db_id: str) -> Path:
    return db_dir / db_id / f"{db_id}.sqlite"


def load_items(split: str, spider_dir: Path) -> list[dict]:
    qfile, db_dir, _ = spider_paths(split, spider_dir)
    key = hashlib.sha1(f"{qfile.resolve()}:{qfile.stat().st_mtime_ns}".encode()).hexdigest()[:12]
    cache = settings.cache_dir / f"spider_{split}_items_{key}.json"  # hardness parsing is slow; cache per file
    if cache.exists():
        return json.loads(cache.read_text())
    items = []
    for i, ex in enumerate(json.loads(qfile.read_text())):
        dbp = str(db_path(db_dir, ex["db_id"]))
        try:
            gt = sorted(tables_in_sql(ex["query"], dialect="sqlite"))
        except Exception:
            gt = []
        items.append({"id": f"{split}-{i}", "db_id": ex["db_id"], "question": ex["question"],
                      "gold_sql": ex["query"], "gold_tables": gt, "tier": hardness(dbp, ex["query"]),
                      "expected": "answer", "order_matters": "order by" in ex["query"].lower()})
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(items))
    return items


def stratified_sample(items: list[dict], n: int, seed: int = 0) -> list[dict]:
    """n questions with the same hardness mix as the split (largest-remainder rounding), seeded."""
    if not n or n >= len(items):
        return items
    rng = random.Random(seed)
    by = defaultdict(list)
    for it in items:
        by[it["tier"]].append(it)
    quota = {t: n * len(v) / len(items) for t, v in by.items()}
    alloc = {t: int(q) for t, q in quota.items()}
    for t in sorted(quota, key=lambda t: quota[t] - alloc[t], reverse=True)[: n - sum(alloc.values())]:
        alloc[t] += 1
    out = []
    for t in sorted(by):
        out += rng.sample(by[t], alloc[t])
    order = {it["id"]: i for i, it in enumerate(items)}
    return sorted(out, key=lambda it: order[it["id"]])


def summarize(scores: list[dict], has_ts: bool) -> dict:
    def block(rs):
        n = len(rs)
        out = {"n": n,
               "official_ex": sum(r["ex"] for r in rs) / n,
               "relaxed_ex": sum(r["relaxed"] for r in rs) / n,
               "valid_sql_rate": sum(r["valid_sql"] for r in rs) / n,
               "join_recall_first_context": (sum(r["join_recall_first"] for r in rs if "join_recall_first" in r)
                                             / max(1, sum(1 for r in rs if "join_recall_first" in r))),
               "avg_input_tokens": sum(r["input_tokens"] for r in rs) / n,
               "llm_calls_per_question": sum(r["retries"] + 1 for r in rs) / n,
               "avg_latency_ms": sum(r["total_ms"] for r in rs) / n}
        if has_ts:
            out["official_ts"] = sum(r["ts"] for r in rs) / n
        return out
    by = defaultdict(list)
    for r in scores:
        by[r["tier"]].append(r)
    return {"overall": block(scores), **{t: block(by[t]) for t in LEVELS + ["unparsed"] if by.get(t)}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=list(SPLITS), default="dev")
    ap.add_argument("--spider-dir", default=str(settings.spider_dir))
    ap.add_argument("--sample", type=int, default=200, help="0 = whole split")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--config", choices=["full", "final", "m3"], default="final")
    ap.add_argument("--generator", choices=["llm", "oracle"], default="llm")
    ap.add_argument("--model", default=settings.llm_model)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--no-official-crosscheck", action="store_true")
    args = ap.parse_args()

    spider_dir = Path(args.spider_dir).expanduser()
    _, db_dir, table_file = spider_paths(args.split, spider_dir)
    suite = spider_dir / "testsuite_database"
    has_ts = args.split == "dev" and suite.exists()
    items = stratified_sample(load_items(args.split, spider_dir), args.sample, args.seed)
    print(f"Spider {args.split}: {len(items)} questions over {len({i['db_id'] for i in items})} databases; "
          f"hardness {dict(Counter(i['tier'] for i in items))}; test-suite={'yes' if has_ts else 'no'}")

    retrieval = replace(FINAL_RETRIEVAL if args.config == "final" else M3_RETRIEVAL, glossary=False)
    pcfg = PipelineConfig(strategy="full" if args.config == "full" else "rag", retrieval=retrieval,
                          prompt_version="generic", max_retries=settings.max_retries)
    if args.generator == "oracle":
        cur = threading.local()
        generate = lambda system, messages: OracleResponse(f"<sql>{cur.sql}</sql>")  # noqa: E731
        model, client = "oracle", None
    else:
        client = make_client(args.model, repeat=args.repeat)
        generate, model, cur = client.complete, args.model, None

    embedder = None
    if pcfg.strategy == "rag":
        from sda.embed import Embedder
        embedder = Embedder()
    schemas, retrievers, lock = {}, {}, threading.Lock()
    for db_id in sorted({it["db_id"] for it in items}):  # build once, share across threads (read-only)
        schemas[db_id] = introspect(Database(f"sqlite:///{db_path(db_dir, db_id)}"))
        if embedder:
            retrievers[db_id] = SchemaRetriever(schemas[db_id], embedder)
    local = threading.local()

    def run(it):
        pipes = getattr(local, "pipes", None) or {}
        local.pipes = pipes
        if it["db_id"] not in pipes:
            db = Database(f"sqlite:///{db_path(db_dir, it['db_id'])}")
            pipes[it["db_id"]] = Pipeline(db, schemas[it["db_id"]], retrievers.get(it["db_id"]), generate,
                                          pcfg, glossary="")
        pipe = pipes[it["db_id"]]
        if cur is not None:
            cur.sql = it["gold_sql"]
        trace = pipe.answer(it["question"])
        pred = trace.get("sql", "") if trace["status"] == "answered" else ""
        dbp = str(db_path(db_dir, it["db_id"]))
        s = {"id": it["id"], "db_id": it["db_id"], "tier": it["tier"], "status": trace["status"],
             "valid_sql": trace["status"] == "answered",
             "ex": exec_match(dbp, pred, it["gold_sql"]),
             **{k: trace.get(k, 0) for k in ("retries", "widened", "input_tokens", "output_tokens", "total_ms")}}
        if has_ts:
            s["ts"] = exec_match(dbp, pred, it["gold_sql"], suite_dir=str(suite)) if s["ex"] else False
        try:
            gold_rows = pipe.db.execute(it["gold_sql"], max_rows=100_000).rows
            pred_rows = pipe.db.execute(pred, max_rows=100_000).rows if pred else []
            s["relaxed"] = s["valid_sql"] and results_match(gold_rows, pred_rows, it["order_matters"])
        except Exception:
            s["relaxed"] = False
        if it["gold_tables"]:
            s["join_recall_first"] = {t.lower() for t in it["gold_tables"]} <= \
                {t.lower() for t in trace["first_context_tables"]}
        with lock:
            print(("OK " if s["ex"] else "XX ") + f"{it['tier']:<6} {it['db_id']:<24} {it['question'][:70]}",
                  flush=True)
        return it, trace, pred, s

    with ThreadPoolExecutor(max_workers=1 if args.generator == "oracle" else args.workers) as ex:
        results = list(ex.map(run, items))

    name = f"spider-{args.split}{len(items)}__{args.config}__{model}__r{args.repeat}"
    out = settings.results_dir / "final" / "spider"
    out.mkdir(parents=True, exist_ok=True)
    with (out / f"{name}.jsonl").open("w") as f:
        for it, trace, pred, s in results:
            f.write(json.dumps({"item": it, "score": s, "pred": pred, "trace": trace_to_json(trace)}, default=str) + "\n")
    (out / f"{name}.gold.txt").write_text("".join(f"{it['gold_sql']}\t{it['db_id']}\n" for it, *_ in results))
    (out / f"{name}.pred.txt").write_text("".join((p.replace("\n", " ").strip() or "SELECT") + "\n"
                                                  for _, _, p, _ in results))
    summary = {"run": name, "split": args.split, "config": args.config, "model": model, "repeat": args.repeat,
               "databases": len(schemas), "sample_seed": args.seed, "metrics": summarize([r[3] for r in results], has_ts)}
    if not args.no_official_crosscheck:
        report = run_official(out / f"{name}.gold.txt", out / f"{name}.pred.txt", db_dir, table_file, "all")
        (out / f"{name}.official.txt").write_text(report)
        summary["official_report"] = f"{name}.official.txt"
        # The official script replaces the substring "value" with "1" in every prediction (a leftover for
        # value-less parsers), which breaks correct queries over columns such as Value_Points. Our main
        # number applies the same official comparison (eval_exec_match) per question without that rewrite;
        # the script's own figure is kept for transparency.
        m = re.search(r"^execution\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", report, re.M)
        e = re.search(r"^exact match\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", report, re.M)
        if m:
            summary["official_script"] = {"execution_all": float(m.group(5)),
                                          "exact_match_all": float(e.group(5)) if e else None,
                                          "note": 'script rewrites "value" -> "1" in predictions'}
    (out / f"{name}.summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary["metrics"], indent=2))
    print(f"wrote {out / name}.jsonl")


if __name__ == "__main__":
    main()
