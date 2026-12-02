"""Experiment R: schema-retrieval quality, independent of the LLM.

For every answerable gold question the gold tables are the physical tables in its
gold SQL. A retrieval config is scored by
  * JoinRecall  - fraction of questions where ALL gold tables were retrieved
                  (if any table is missing, the SQL cannot be correct)
  * TableRecall - mean fraction of gold tables retrieved
  * Precision   - mean fraction of retrieved tables that are gold tables
  * #tables, ctx_tokens - context size handed to the LLM (tokens ~ chars/4)
across schema sizes 15 -> 235 tables (base + distractors, data/distractors.py).

    python -m eval.retrieval_eval            # full grid, writes results/retrieval_*.{csv,json,md}
"""
from __future__ import annotations

import csv
import json
import time
from collections import defaultdict
from pathlib import Path

from data.distractors import scaled_schema
from sda.config import settings
from sda.db import Database
from sda.embed import Embedder
from sda.retrieval import RetrievalConfig, SchemaRetriever
from sda.schema import introspect, render_ddl

GOLD = Path(__file__).parent / "gold" / "gold_ecommerce.jsonl"
SIZES = [15, 30, 60, 120, 235]


def hop_bucket(n: int) -> str:
    return "1 table" if n == 1 else "2-3 tables" if n <= 3 else "4+ tables"


def evaluate(retriever: SchemaRetriever, schema, items, cfg: RetrievalConfig, keep_details=False):
    rows, details = [], []
    t0 = time.perf_counter()
    for it in items:
        gold = set(it["gold_tables"])
        r = retriever.retrieve(it["question"], cfg)
        got = set(r.tables)
        hit = gold <= got
        rows.append({"tier": it["tier"], "bucket": hop_bucket(len(gold)), "all": hit,
                     "recall": len(gold & got) / len(gold), "precision": len(gold & got) / len(got),
                     "ntables": len(got), "tokens": len(render_ddl(schema.subset(got))) / 4})
        if keep_details:
            details.append({"id": it["id"], "question": it["question"], "gold": sorted(gold),
                            "anchors": r.anchors, "added_by_graph": r.added_by_graph,
                            "missing": sorted(gold - got), "hit": hit})
    ms = (time.perf_counter() - t0) * 1000 / len(items)
    return rows, details, ms


def agg(rows, key=None):
    groups = defaultdict(list)
    for r in rows:
        groups[r[key] if key else "all"].append(r)
    out = {}
    for g, rs in groups.items():
        n = len(rs)
        out[g] = {"n": n, "join_recall": sum(r["all"] for r in rs) / n,
                  "table_recall": sum(r["recall"] for r in rs) / n,
                  "precision": sum(r["precision"] for r in rs) / n,
                  "ntables": sum(r["ntables"] for r in rs) / n,
                  "tokens": sum(r["tokens"] for r in rs) / n}
    return out


def main():
    out_dir = settings.results_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    items = [json.loads(l) for l in GOLD.open()]
    items = [i for i in items if i["expected"] == "answer"]
    base = introspect(Database())
    emb = Embedder()

    grid = []
    for method in ("bm25", "dense", "hybrid"):
        for k in (2, 3, 4, 5, 6):
            for exp in ("none", "fk1", "steiner", "steiner_w"):
                grid.append(RetrievalConfig(method=method, k=k, expansion=exp, column_docs=True, glossary=False))
    # every field explicit: the grid must not depend on RetrievalConfig defaults
    R = lambda m, k, e, col=True, com=True, gl=False: RetrievalConfig(m, k, e, column_docs=col, use_comments=com, glossary=gl)
    ablations = [R("hybrid", 4, "steiner_w", col=False),
                 R("dense", 4, "steiner_w", col=False),
                 R("hybrid", 4, "steiner_w", com=False),
                 R("hybrid", 4, "none", com=False),
                 R("hybrid", 4, "none", gl=True),
                 R("hybrid", 4, "steiner_w", gl=True),
                 R("hybrid", 4, "steiner_w", col=False, gl=True),
                 R("hybrid", 3, "steiner_w", col=False, gl=True),
                 R("hybrid", 5, "steiner_w", col=False, gl=True)]

    csv_rows, details_out = [], {}
    for size in SIZES:
        schema = scaled_schema(base, size)
        full_tokens = len(render_ddl(schema)) / 4
        retrievers = {}
        for uc in (True, False):
            retrievers[uc] = SchemaRetriever(schema, emb, use_comments=uc)
        print(f"\n== schema size {len(schema.tables)} tables, full-schema context ~{full_tokens:.0f} tokens")
        csv_rows.append({"size": len(schema.tables), "config": "full-schema", "method": "full", "k": "",
                         "expansion": "", "column_docs": "", "use_comments": True, "group": "all",
                         "n": len(items), "join_recall": 1.0, "table_recall": 1.0,
                         "precision": None, "ntables": len(schema.tables), "tokens": full_tokens, "ms": 0})
        for cfg in grid + ablations:
            keep = size in (15, 235) and cfg.name in ("dense-k3-none", "hybrid-k4-none", "hybrid-k4-steiner",
                                                     "hybrid-k4-steiner_w", "dense-k4-steiner_w",
                                                     "hybrid-k4-steiner_w-nocol-gloss")
            rows, details, ms = evaluate(retrievers[cfg.use_comments], schema, items, cfg, keep)
            if keep:
                details_out[f"{len(schema.tables)}::{cfg.name}"] = details
            for key in (None, "tier", "bucket"):
                for g, m in agg(rows, key).items():
                    csv_rows.append({"size": len(schema.tables), "config": cfg.name, "method": cfg.method,
                                     "k": cfg.k, "expansion": cfg.expansion, "column_docs": cfg.column_docs,
                                     "use_comments": cfg.use_comments, "group": g, **m, "ms": ms})
            a = agg(rows)["all"]
            if cfg.k == 4 or cfg in ablations:
                print(f"  {cfg.name:<32} JoinRecall={a['join_recall']:.3f} TableRecall={a['table_recall']:.3f} "
                      f"P={a['precision']:.3f} tables={a['ntables']:.1f} tok={a['tokens']:.0f} {ms:.1f}ms/q")
    with (out_dir / "retrieval_grid.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(csv_rows[1].keys()))
        w.writeheader()
        w.writerows(csv_rows)
    (out_dir / "retrieval_details.json").write_text(json.dumps(details_out, indent=1))
    print(f"\nwrote {out_dir/'retrieval_grid.csv'} ({len(csv_rows)} rows)")


if __name__ == "__main__":
    main()
