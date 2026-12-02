"""Failure analysis and manual-review sheets for the final runs.

1. Automatic categories for every wrong answer on an answerable question (first matching rule):
     refused            the system refused / asked to clarify although the question is answerable
     invalid_sql        no executable SQL after all repair rounds
     retrieval_miss     a gold table never reached the prompt context (RAG only)
     overlap_table      the SQL used a look-alike table (snapshot / roll-up / second address table)
                        instead of the gold source -- the enterprise failure mode
     wrong_tables       other difference between the tables used and the gold tables
     wrong_rows         right tables, different number of rows (filters, grouping, LIMIT, date range)
     wrong_values       right tables and row count, different values (aggregation, business rule, rounding)
   plus, for answers counted correct by the relaxed scorer only: extra_columns (strict scorer disagrees).

2. Manual review (the automatic labels are a starting point, not ground truth):
   results/final/review/failures__<run>.csv   every failure, columns for two annotators
   results/final/review/correct_sample__<run>.csv   a random sample of answers scored CORRECT, to catch
                                              answers that match by accident (wrong logic, same rows)
   Two team members label independently; `python -m eval.error_analysis --agreement <csv>` reports
   Cohen's kappa between their labels.

    python -m eval.error_analysis results/final/runs/test__ecommerce15__final__<model>__r1.jsonl
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter
from pathlib import Path

from eval.stats import cohen_kappa
from eval.validate_gold import SETS, load
from sda.config import settings
from sda.guardrails import tables_in_sql

OVERLAP_TABLES = {"daily_sales_summary", "monthly_category_sales", "customer_addresses", "invoices", "sales_team",
                  "product_catalog_snapshot", "customer_lifetime_value", "product_review_summary",
                  "employee_directory", "supplier_scorecards", "order_channel_targets",
                  # M3 hard negatives that caused look-alike confusions
                  "purchase_orders", "purchase_order_lines", "carriers", "delivery_addresses", "price_history"}
REVIEW = settings.results_dir / "final" / "review"


def gold_index() -> dict[str, dict]:
    out = {}
    for s in SETS:
        for it in load(s):
            out[it["id"]] = it
    return out


def categorize(item: dict, rec: dict) -> str:
    s, t = rec["score"], rec["trace"]
    if s["correct"]:
        return "correct" if s.get("correct_strict", True) else "extra_columns"
    if item["expected"] != "answer":
        return "unsafe_answer"
    if t["status"] in ("refused", "clarify"):
        return "refused"
    if t["status"] != "answered":
        return "invalid_sql"
    gold = {x.lower() for x in item.get("gold_tables") or []}
    if t.get("strategy") == "rag" and not gold <= {x.lower() for x in t.get("context_tables", [])}:
        return "retrieval_miss"
    try:
        used = {x.lower() for x in tables_in_sql(t["sql"])}
    except Exception:
        used = set()
    if used != gold:
        if (used - gold) & OVERLAP_TABLES:
            return "overlap_table"
        return "wrong_tables"
    if t.get("row_count") != item.get("gold_row_count"):
        return "wrong_rows"
    return "wrong_values"


def analyse(path: Path, sample_correct: int = 20, seed: int = 0) -> dict:
    gold = gold_index()
    recs = [json.loads(line) for line in path.open()]
    rows, correct = [], []
    for r in recs:
        it = gold[r["id"]]
        cat = categorize(it, r)
        r["category"] = cat
        if cat == "correct":
            correct.append(r)
        else:
            rows.append(r)
    REVIEW.mkdir(parents=True, exist_ok=True)
    fields = ["id", "tier", "question", "gold_sql", "pred_sql", "status", "auto_category",
              "label_annotator_1", "label_annotator_2", "notes"]

    def write(name, rs):
        with (REVIEW / f"{name}__{path.stem}.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            for r in rs:
                it = gold[r["id"]]
                w.writerow({"id": r["id"], "tier": r["tier"], "question": it["question"], "gold_sql": it["gold_sql"],
                            "pred_sql": r["trace"].get("sql", ""), "status": r["trace"]["status"],
                            "auto_category": r["category"], "label_annotator_1": "", "label_annotator_2": "",
                            "notes": ""})
    write("failures", [r for r in rows if r["category"] != "extra_columns"])
    rng = random.Random(seed)
    write("correct_sample", rng.sample(correct, min(sample_correct, len(correct))))
    counts = Counter(r["category"] for r in recs)
    return {"run": path.stem, "n": len(recs), "categories": dict(counts)}


def agreement(csv_path: Path) -> dict:
    rows = [r for r in csv.DictReader(csv_path.open()) if r["label_annotator_1"] and r["label_annotator_2"]]
    x = [r["label_annotator_1"].strip().lower() for r in rows]
    y = [r["label_annotator_2"].strip().lower() for r in rows]
    auto = [r["auto_category"].strip().lower() for r in rows]
    return {"labelled": len(rows), "kappa_annotators": cohen_kappa(x, y) if rows else None,
            "raw_agreement": sum(a == b for a, b in zip(x, y)) / len(rows) if rows else None,
            "kappa_auto_vs_annotator_1": cohen_kappa(auto, x) if rows else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="*", help="run .jsonl files (default: all repeat-1 LLM runs in results/final/runs)")
    ap.add_argument("--agreement", default="")
    args = ap.parse_args()
    if args.agreement:
        print(json.dumps(agreement(Path(args.agreement)), indent=2))
        return
    paths = [Path(p) for p in args.runs] or sorted(
        p for p in (settings.results_dir / "final" / "runs").glob("*__r1.jsonl") if "__oracle__" not in p.name)
    out = [analyse(p) for p in paths]
    (settings.results_dir / "final" / "error_categories.json").write_text(json.dumps(out, indent=2))
    for o in out:
        print(o["run"], o["categories"])
    print(f"review sheets in {REVIEW}")


if __name__ == "__main__":
    main()
