"""Retrieval-configuration selection on the DEV set, then one held-out measurement (no LLM).

Step 1 (development): candidate configurations -- the Milestone 3 configuration plus the post-M3
changes (table-name matching, value index) and k -- are scored on the 51 answerable dev questions
over three schemas: the real 15-table database, the M3 schema-only 235-table padding, and the real
235-table enterprise database. The rule for picking the final configuration is fixed in advance:
highest mean JoinRecall over the two 235-table schemas, ties broken by fewer prompt tokens.

Step 2 (held out): the chosen configuration and the M3 configuration are scored once on the test
questions (15-table and enterprise database) and on the enterprise questions. These numbers were
not used to choose anything.

    python -m eval.retrieval_select        # writes results/final/retrieval_{select,heldout}.csv
"""
from __future__ import annotations

import csv
import json
from dataclasses import replace

from data.distractors import scaled_schema
from data.enterprise import enterprise_url
from eval.retrieval_eval import agg, evaluate
from eval.validate_gold import load
from sda.config import settings
from sda.db import Database
from sda.embed import Embedder
from sda.retrieval import RetrievalConfig, SchemaRetriever
from sda.schema import introspect, render_ddl

M3 = RetrievalConfig("hybrid", 5, "steiner_w", column_docs=False, glossary=True)
CANDIDATES = [M3,
              replace(M3, name_match=True),
              replace(M3, value_links=True),
              replace(M3, name_match=True, value_links=True),
              replace(M3, k=4, name_match=True, value_links=True),
              replace(M3, k=6, name_match=True, value_links=True),
              replace(M3, k=6)]
OUT = settings.results_dir / "final"


def schemas():
    base = introspect(Database())
    ent = introspect(Database(enterprise_url()))
    return {"15": base, "235-padded": scaled_schema(base, 235), "235-enterprise": ent}


def answerable(items):
    return [i for i in items if i["expected"] == "answer" and i.get("gold_tables")]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    emb = Embedder()
    sch = schemas()
    retr = {k: SchemaRetriever(s, emb) for k, s in sch.items()}
    dev = answerable(load("dev"))

    # ---------------- step 1: selection on dev
    rows, score = [], {}
    print(f"DEV selection on {len(dev)} answerable questions")
    for cfg in CANDIDATES:
        line = f"  {cfg.name:<44}"
        jr235 = []
        for sname, schema in sch.items():
            r, _, ms = evaluate(retr[sname], schema, dev, cfg)
            for g, m in agg(r, None).items():
                rows.append({"stage": "select-dev", "schema": sname, "config": cfg.name, "group": g, **m})
            for g, m in agg(r, "bucket").items():
                rows.append({"stage": "select-dev", "schema": sname, "config": cfg.name, "group": g, **m})
            a = agg(r)["all"]
            line += f" {sname}: JR={a['join_recall']:.3f} tok={a['tokens']:.0f} |"
            if sname.startswith("235"):
                jr235.append((a["join_recall"], a["tokens"]))
        score[cfg] = (sum(j for j, _ in jr235) / 2, -sum(t for _, t in jr235) / 2)
        print(line)
    final = max(CANDIDATES, key=lambda c: score[c])
    print(f"\nselected (dev rule): {final.name}")
    (OUT / "final_retrieval.json").write_text(json.dumps(
        {"name": final.name, "config": final.__dict__, "selected_on": "dev",
         "rule": "max mean JoinRecall over 235-padded and 235-enterprise, tie -> fewer tokens"}, indent=2))

    # ---------------- step 2: held-out measurement
    test = answerable(load("test"))
    ent = answerable(load("enterprise"))
    held = [("test", "15", test), ("test", "235-enterprise", test), ("enterprise", "235-enterprise", ent)]
    print("\nHELD-OUT (not used for selection)")
    for set_name, sname, items in held:
        full_tok = len(render_ddl(sch[sname])) / 4
        rows.append({"stage": "heldout", "schema": sname, "config": f"full-schema[{set_name}]", "group": "all",
                     "n": len(items), "join_recall": 1.0, "table_recall": 1.0, "precision": None,
                     "ntables": len(sch[sname].tables), "tokens": full_tok})
        for cfg in (M3, final) if final != M3 else (M3,):
            r, _, _ = evaluate(retr[sname], sch[sname], items, cfg)
            for key in (None, "bucket", "tier"):
                for g, m in agg(r, key).items():
                    rows.append({"stage": "heldout", "schema": sname, "config": f"{cfg.name}[{set_name}]",
                                 "group": g, **m})
            a = agg(r)["all"]
            print(f"  {set_name:<10} @{sname:<15} {cfg.name:<44} JR={a['join_recall']:.3f} "
                  f"TR={a['table_recall']:.3f} tables={a['ntables']:.1f} tok={a['tokens']:.0f}")
    with (OUT / "retrieval_select.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["stage", "schema", "config", "group", "n", "join_recall", "table_recall",
                                          "precision", "ntables", "tokens"])
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {OUT / 'retrieval_select.csv'}")


if __name__ == "__main__":
    main()
