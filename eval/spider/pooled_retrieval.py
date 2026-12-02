"""Large-schema retrieval on REAL schemas: all Spider databases pooled into one catalogue (no LLM).

Our enterprise database is still one we generated. As an independent check with schemas written by
many different people, we pool the tables of all 206 Spider databases (train + dev + test, ~1,000
tables) into one schema, as in an enterprise catalogue where many teams' tables coexist, e.g. dozens of
`students`, `employees` and `orders` tables with overlapping meaning. Each table is renamed
<db_id>__<table>; foreign keys stay within their database.

For questions of the Spider TEST split (sampled, stratified by hardness) we measure whether retrieval
puts ALL gold tables of the question's own database into the context (JoinRecall), whether the top
anchor comes from the right database, and the context size. Retrieval configs: the M3 config and the
frozen final config (glossary off: it is specific to our e-commerce schema).

    python -m eval.spider.pooled_retrieval --sample 300
"""
from __future__ import annotations

import argparse
import csv
import json
from dataclasses import replace
from pathlib import Path

from eval.configs import FINAL_RETRIEVAL, M3_RETRIEVAL
from eval.spider.run_spider import load_items, stratified_sample
from sda.config import settings
from sda.db import Database
from sda.embed import Embedder
from sda.retrieval import SchemaRetriever
from sda.schema import ForeignKey, Schema, Table, introspect, render_ddl


def pooled_schema(spider_dir: Path) -> Schema:
    tables: dict[str, Table] = {}
    db_root = spider_dir / "test_database"  # contains all 206 databases (train, dev and test)
    for d in sorted(p for p in db_root.iterdir() if p.is_dir()):
        f = d / f"{d.name}.sqlite"
        if not f.exists():
            continue
        s = introspect(Database(f"sqlite:///{f}"))
        for t in s.tables.values():
            name = f"{d.name}__{t.name}"
            fks = [ForeignKey(name, fk.column, f"{d.name}__{fk.ref_table}", fk.ref_column) for fk in t.foreign_keys]
            tables[name] = Table(name, t.columns, t.comment, fks)
    return Schema(tables)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=300)
    args = ap.parse_args()
    spider_dir = settings.spider_dir
    schema = pooled_schema(spider_dir)
    print(f"pooled schema: {len(schema.tables)} tables, {len(schema.foreign_keys)} foreign keys, "
          f"~{len(render_ddl(schema)) / 4:,.0f} prompt tokens for the full schema")
    items = stratified_sample(load_items("test", spider_dir), args.sample, seed=0)
    retriever = SchemaRetriever(schema, Embedder())
    lower = {n.lower(): n for n in schema.tables}
    rows = []
    for cfg in (replace(M3_RETRIEVAL, glossary=False), replace(FINAL_RETRIEVAL, glossary=False)):
        hits = top_db = n = 0
        ntab = tok = 0.0
        per_level: dict[str, list[bool]] = {}
        for it in items:
            gold = {lower.get(f"{it['db_id']}__{t}".lower()) for t in it["gold_tables"]}
            if not it["gold_tables"] or None in gold:
                continue
            r = retriever.retrieve(it["question"], cfg)
            got = set(r.tables)
            ok = gold <= got
            hits += ok
            top_db += r.anchors[0].split("__")[0] == it["db_id"]
            per_level.setdefault(it["tier"], []).append(ok)
            ntab += len(got)
            tok += len(render_ddl(schema.subset(got))) / 4
            n += 1
        row = {"config": cfg.name, "n": n, "join_recall": hits / n, "top_anchor_right_db": top_db / n,
               "avg_tables": ntab / n, "avg_tokens": tok / n,
               **{f"jr_{lvl}": sum(v) / len(v) for lvl, v in sorted(per_level.items())}}
        rows.append(row)
        print(json.dumps(row))
    out = settings.results_dir / "final" / "spider_pooled_retrieval.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    meta = {"tables": len(schema.tables), "foreign_keys": len(schema.foreign_keys),
            "full_schema_tokens": len(render_ddl(schema)) / 4}
    (out.with_suffix(".meta.json")).write_text(json.dumps(meta))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
