"""Re-score saved runs after a scorer change, without calling the LLM again.

The final SQL of every answered question is re-executed on the database (deterministic),
compared with the gold result using the current eval.metrics, and the summary is rewritten.

    python -m eval.rescore                      # all results/runs/*.jsonl except oracle runs
"""
from __future__ import annotations

import json

from eval.run_eval import GOLD, score, summarize
from sda.config import settings
from sda.db import Database


def main():
    db = Database()
    gold = {g["id"]: g for g in map(json.loads, GOLD.open())}
    gold_rows = {i: db.execute(g["gold_sql"], max_rows=100_000).rows for i, g in gold.items() if g["gold_sql"]}
    for path in sorted((settings.results_dir / "runs").glob("*.jsonl")):
        if path.name.startswith(("oracle", "spider")):
            continue
        recs = [json.loads(l) for l in path.open()]
        changed = []
        for r in recs:
            t = r["trace"]
            if t["status"] == "answered":
                t["rows"] = db.execute(t["sql"]).rows  # full-precision rows for scoring
            new = score(gold[r["id"]], t, gold_rows.get(r["id"], []))
            if new["correct"] != r["score"]["correct"]:
                changed.append(f"{r['id']}:{r['score']['correct']}->{new['correct']}")
            r["score"] = new
            if "rows" in t:
                t["rows"] = [[None if v is None else str(v) for v in row] for row in t["rows"][:50]]
        path.write_text("".join(json.dumps(r, default=str) + "\n" for r in recs))
        spath = path.with_suffix(".summary.json")
        summary = json.loads(spath.read_text())
        summary["metrics"] = summarize([r["score"] for r in recs], summary["model"])
        spath.write_text(json.dumps(summary, indent=2))
        print(f"{path.stem}: EX={summary['metrics']['overall']['execution_accuracy']:.3f}  changed: {changed or 'none'}")


if __name__ == "__main__":
    main()
