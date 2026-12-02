"""Execute every gold query, check it passes the guardrails, and write gold_ecommerce.jsonl.

    python -m eval.validate_gold
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from eval.gold.gold_ecommerce import records
from sda.db import Database
from sda.guardrails import tables_in_sql, validate_sql
from sda.schema import introspect

OUT = Path(__file__).parent / "gold" / "gold_ecommerce.jsonl"


def main():
    db = Database()
    schema = introspect(db)
    recs, problems = records(), []
    for r in recs:
        if not r["gold_sql"]:
            r["gold_tables"] = []
            continue
        r["gold_tables"] = sorted(tables_in_sql(r["gold_sql"]))
        v = validate_sql(r["gold_sql"], schema)
        if not v.ok:
            problems.append(f"{r['id']}: guardrail rejected gold SQL ({v.category}: {v.message})")
        res = db.execute(r["gold_sql"], max_rows=100_000)
        r["gold_row_count"] = len(res.rows)
        if not res.rows or all(v is None for v in res.rows[0]):
            problems.append(f"{r['id']}: empty / NULL gold result")
        if res.rows and len(res.rows) == 1 and len(res.rows[0]) == 1 and res.rows[0][0] in (0,):
            problems.append(f"{r['id']}: gold answer is 0 (weak test)")
    with OUT.open("w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")
    tiers = Counter(r["tier"] for r in recs)
    ntab = Counter(len(r["gold_tables"]) for r in recs if r["gold_tables"])
    print(f"{len(recs)} questions: {dict(tiers)}")
    print("tables per gold query:", dict(sorted(ntab.items())))
    print("\n".join(problems) or "All gold queries execute, pass guardrails and return non-empty results.")


if __name__ == "__main__":
    main()
