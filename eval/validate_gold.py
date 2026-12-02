"""Execute every gold query, check it passes the guardrails, and write the gold JSONL files.

    python -m eval.validate_gold

Sets (see eval/gold/):
  dev        gold_ecommerce.py  -> gold_ecommerce.jsonl   (63, used during development)
  test       gold_test.py       -> gold_test.jsonl        (held out, 15-table database)
  enterprise gold_enterprise.py -> gold_enterprise.jsonl  (held out, 235-table enterprise database)
Gold queries run with the pinned reference date (SDA_TODAY), like every evaluation run.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from eval.gold import gold_ecommerce, gold_enterprise, gold_test
from sda.db import Database
from sda.guardrails import tables_in_sql, validate_sql
from sda.schema import introspect

GOLD_DIR = Path(__file__).parent / "gold"
SETS = {"dev": (gold_ecommerce, "gold_ecommerce.jsonl"), "test": (gold_test, "gold_test.jsonl"),
        "enterprise": (gold_enterprise, "gold_enterprise.jsonl")}


def database_for(name: str) -> Database:
    if name == "enterprise":
        from data.enterprise import enterprise_url
        return Database(enterprise_url())
    return Database()


def load(set_name: str) -> list[dict]:
    return [json.loads(line) for line in (GOLD_DIR / SETS[set_name][1]).open()]


def validate(set_name: str) -> list[str]:
    module, fname = SETS[set_name]
    recs = module.records()
    db = database_for(recs[0]["db"])
    schema = introspect(db, with_samples=False)
    problems = []
    ids = Counter(r["id"] for r in recs)
    problems += [f"duplicate id {i}" for i, n in ids.items() if n > 1]
    for r in recs:
        if not r["gold_sql"]:
            r["gold_tables"] = []
            continue
        r["gold_tables"] = sorted(tables_in_sql(r["gold_sql"]))
        v = validate_sql(r["gold_sql"], schema)
        if not v.ok:
            problems.append(f"{r['id']}: guardrail rejected gold SQL ({v.category}: {v.message})")
        try:
            res = db.execute(r["gold_sql"], max_rows=100_000)
        except Exception as e:
            problems.append(f"{r['id']}: gold SQL fails: {str(e).splitlines()[0]}")
            continue
        r["gold_row_count"] = len(res.rows)
        if not res.rows or all(v is None for v in res.rows[0]):
            problems.append(f"{r['id']}: empty / NULL gold result")
        if res.rows and len(res.rows) == 1 and len(res.rows[0]) == 1 and res.rows[0][0] in (0,):
            problems.append(f"{r['id']}: gold answer is 0 (weak test)")
    with (GOLD_DIR / fname).open("w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")
    tiers = Counter(r["tier"] for r in recs)
    ntab = Counter(len(r["gold_tables"]) for r in recs if r["gold_tables"])
    print(f"[{set_name}] {len(recs)} questions: {dict(tiers)}")
    print(f"[{set_name}] tables per gold query:", dict(sorted(ntab.items())))
    return problems


def main():
    problems = []
    for s in SETS:
        problems += validate(s)
    print("\n".join(problems) or "All gold queries execute, pass guardrails and return non-empty results.")


if __name__ == "__main__":
    main()
