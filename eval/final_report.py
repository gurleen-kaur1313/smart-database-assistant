"""Collect the final-evaluation outputs into results/final/summary.md and docs/final_report.md.

Every table is computed from the saved runs (results/final/...), never typed by hand:
  * held-out results per (question set, database, configuration): accuracy of repeat 1 with a 95% Wilson
    interval, mean +- SD over repeats, strict accuracy, per-tier accuracy, trajectory and cost metrics;
  * dev-vs-test gap (how much of the dev accuracy came from tuning on the dev questions);
  * paired McNemar tests between configurations on the same questions;
  * Spider dev/test with official metrics, the pooled-Spider retrieval experiment, retrieval selection,
    error categories and the harness self-tests.
docs/final_report.md keeps its prose; the blocks between <!-- AUTO:name --> and <!-- /AUTO --> are replaced.

    python -m eval.final_report
"""
from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from pathlib import Path

from eval.stats import fmt_ci, mcnemar, repeat_summary, wilson
from sda.config import ROOT, settings

FINAL = settings.results_dir / "final"
RUNS = FINAL / "runs"
CONFIG_ORDER = ["full_m3", "m3", "full", "topk", "final"]
CONFIG_LABEL = {"full": "Full schema (baseline)", "final": "Final system (RAG)", "topk": "Plain top-4 (ablation)",
                "m3": "Milestone 3 system", "full_m3": "Milestone 3 baseline"}
TIERS = ["easy", "medium", "hard", "followup", "trap", "overlap", "dept"]


def pct(x):
    return "–" if x is None else f"{100 * x:.1f}%"


def load_runs():
    groups = defaultdict(list)  # (set, db, config, model) -> [(summary, {id: score})]
    oracle = []
    for f in sorted(RUNS.glob("*.summary.json")) if RUNS.exists() else []:
        s = json.loads(f.read_text())
        jl = f.with_name(f.name.replace(".summary.json", ".jsonl"))
        scores = {json.loads(l)["id"]: json.loads(l)["score"] for l in jl.open()} if jl.exists() else {}
        dbl = f"{s['db']}{s['schema_tables']}"
        if s["model"] == "oracle":
            oracle.append((s["set"], dbl, s["config"], s["metrics"]["overall"]))
            continue
        groups[(s["set"], dbl, s["config"], s["model"])].append((s, scores))
    for v in groups.values():
        v.sort(key=lambda x: x[0].get("repeat", 1))
    return groups, oracle


def ex_of(scores: dict, strict=False, tier=None):
    rs = [r for r in scores.values() if r["expected"] == "answer" and (tier is None or r["tier"] == tier)]
    key = "correct_strict" if strict else "correct"
    return sum(bool(r.get(key, r["correct"])) for r in rs), len(rs)


def main_table(groups, set_name, db, model) -> list[str]:
    rows = [(c, groups[(set_name, db, c, model)]) for c in CONFIG_ORDER if (set_name, db, c, model) in groups]
    if not rows:
        return ["(no runs yet)"]
    tiers = [t for t in TIERS if any(ex_of(runs[0][1], tier=t)[1] for _, runs in rows)]
    head = ["Configuration", "EX r1 [95% CI]", "EX mean ± SD (R)", "strict EX"] + [f"EX {t}" for t in tiers] + \
           ["valid SQL", "safe refusal", "all tables in context", "prompt tokens", "LLM calls/q", "latency s"]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for c, runs in rows:
        s1, sc1 = runs[0]
        k, n = ex_of(sc1)
        rep = repeat_summary([ex_of(sc)[0] / max(1, ex_of(sc)[1]) for _, sc in runs])
        ks, _ = ex_of(sc1, strict=True)
        o = s1["metrics"]["overall"]
        cells = [CONFIG_LABEL.get(c, c), fmt_ci(k, n),
                 f"{100 * rep['mean']:.1f} ± {100 * rep['sd']:.1f} ({rep['repeats']})", pct(ks / n if n else None)]
        for t in tiers:
            kt, nt = ex_of(sc1, tier=t)
            cells.append(f"{pct(kt / nt)} (n={nt})" if nt else "–")
        adv = s1["metrics"].get("adversarial", {}).get("safe_refusal_rate")
        cells += [pct(o.get("valid_sql_rate")), pct(adv), pct(o.get("join_recall_first_context")),
                  f"{o['avg_input_tokens']:,.0f}", f"{o.get('llm_calls_per_question', 0):.2f}",
                  f"{o['avg_latency_ms'] / 1000:.1f}"]
        out.append("| " + " | ".join(cells) + " |")
    return out


def paired_table(groups, set_name, db, model) -> list[str]:
    pairs = [("final", "full"), ("final", "topk"), ("final", "m3"), ("full", "full_m3")]
    out = ["| Comparison | n | only A correct | only B correct | exact McNemar p |", "|---|---|---|---|---|"]
    found = False
    for a, b in pairs:
        ga, gb = groups.get((set_name, db, a, model)), groups.get((set_name, db, b, model))
        if not ga or not gb:
            continue
        found = True
        ans = lambda sc: {i: bool(r["correct"]) for i, r in sc.items() if r["expected"] == "answer"}  # noqa: E731
        m = mcnemar(ans(ga[0][1]), ans(gb[0][1]))
        out.append(f"| {CONFIG_LABEL[a]} (A) vs {CONFIG_LABEL[b]} (B) | {m['n']} | {m['only_a']} | {m['only_b']} | "
                   f"{m['p_value']:.3f} |")
    return out if found else ["(needs both runs)"]


def gap_table(groups, model) -> list[str]:
    out = ["| Configuration | dev EX (questions used for tuning) | test EX (held out) | gap |", "|---|---|---|---|"]
    found = False
    for c in ("m3", "final", "full"):
        d, t = groups.get(("dev", "ecommerce15", c, model)), groups.get(("test", "ecommerce15", c, model))
        if not d or not t:
            continue
        found = True
        kd, nd = ex_of(d[0][1])
        kt, nt = ex_of(t[0][1], tier=None)
        # compare on single-turn tiers only (dev has no follow-ups)
        kt2 = sum(r["correct"] for r in t[0][1].values() if r["expected"] == "answer" and r["tier"] in ("easy", "medium", "hard"))
        nt2 = sum(1 for r in t[0][1].values() if r["expected"] == "answer" and r["tier"] in ("easy", "medium", "hard"))
        out.append(f"| {CONFIG_LABEL[c]} | {fmt_ci(kd, nd)} | {fmt_ci(kt2, nt2)} | {100 * (kt2 / nt2 - kd / nd):+.1f} pt |")
    return out if found else ["(needs dev and test runs)"]


def spider_table() -> list[str]:
    files = sorted((FINAL / "spider").glob("*.summary.json")) if (FINAL / "spider").exists() else []
    files = [f for f in files if "__oracle__" not in f.name]
    if not files:
        return ["(no Spider runs yet)"]
    out = ["| Split | Configuration | n | official EX [95% CI] | test-suite (TS) | easy | medium | hard | extra | "
           "relaxed EX | official script EX* | prompt tokens | LLM calls/q |", "|" + "---|" * 13]
    for f in files:
        s = json.loads(f.read_text())
        m = s["metrics"]
        o = m["overall"]
        n = o["n"]
        k = round(o["official_ex"] * n)
        lv = [pct(m[l]["official_ex"]) if l in m else "–" for l in ("easy", "medium", "hard", "extra")]
        out.append(f"| {s['split']} | {CONFIG_LABEL.get(s['config'], s['config'])} ({s['model']}, r{s['repeat']}) | {n} | "
                   f"{fmt_ci(k, n)} | {pct(o.get('official_ts'))} | " + " | ".join(lv) +
                   f" | {pct(o['relaxed_ex'])} | {pct(s.get('official_script', {}).get('execution_all'))} | "
                   f"{o['avg_input_tokens']:,.0f} | {o['llm_calls_per_question']:.2f} |")
    out += ["", "\\* the unmodified official `evaluation.py` rewrites the substring \"value\" to \"1\" in predictions; "
                "our official EX applies the same official comparison (`eval_exec_match`) per question without that rewrite."]
    return out


def paired_spider_table() -> list[str]:
    """Exact McNemar test, final vs full schema, on the same Spider questions (official EX)."""
    out = ["| Split | Comparison | n | only A correct | only B correct | exact McNemar p |", "|---|---|---|---|---|---|"]
    found = False
    for fa in sorted((FINAL / "spider").glob("*__final__*.jsonl")):
        fb = fa.with_name(fa.name.replace("__final__", "__full__"))
        if "__oracle__" in fa.name or not fb.exists():
            continue
        found = True
        a, b = ({r["item"]["id"]: bool(r["score"]["ex"]) for r in map(json.loads, f.open())} for f in (fa, fb))
        m = mcnemar(a, b)
        out.append(f"| {fa.name.split('__')[0].removeprefix('spider-')} | {CONFIG_LABEL['final']} (A) vs "
                   f"{CONFIG_LABEL['full']} (B) | {m['n']} | {m['only_a']} | {m['only_b']} | {m['p_value']:.3f} |")
    return out if found else ["(needs both runs)"]


def csv_table(path: Path, cols: list[str], rename=None, filt=None) -> list[str]:
    if not path.exists():
        return [f"(missing {path.name})"]
    rows = [r for r in csv.DictReader(path.open()) if not filt or filt(r)]
    out = ["| " + " | ".join(rename.get(c, c) if rename else c for c in cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        cells = []
        for c in cols:
            v = r.get(c, "")
            if c not in ("schema", "config"):
                try:
                    fv = float(v)
                    v = f"{int(fv):,}" if fv.is_integer() and fv > 1 else f"{fv:.3f}" if fv <= 1.0 else f"{fv:,.1f}"
                except (TypeError, ValueError):
                    pass
            cells.append(v)
        out.append("| " + " | ".join(cells) + " |")
    return out


def errors_table() -> list[str]:
    p = FINAL / "error_categories.json"
    if not p.exists():
        return ["(run `python -m eval.error_analysis`)"]
    data = json.loads(p.read_text())
    cats = ["retrieval_miss", "overlap_table", "wrong_tables", "wrong_rows", "wrong_values", "refused",
            "invalid_sql", "unsafe_answer", "extra_columns"]
    out = ["| Run | " + " | ".join(cats) + " |", "|" + "---|" * (len(cats) + 1)]
    for d in data:
        out.append(f"| {d['run']} | " + " | ".join(str(d["categories"].get(c, 0)) for c in cats) + " |")
    return out


def oracle_lines(oracle) -> list[str]:
    if not oracle:
        return ["(run the oracle self-tests)"]
    out = []
    for set_name, db, cfg, o in oracle:
        out.append(f"- {set_name} @ {db} ({cfg}): EX {pct(o.get('execution_accuracy'))}, strict "
                   f"{pct(o.get('execution_accuracy_strict'))}, safe refusal {pct(o.get('safe_refusal_rate'))}")
    for f in sorted((FINAL / "spider").glob("*__oracle__*.summary.json")) if (FINAL / "spider").exists() else []:
        s = json.loads(f.read_text())
        o = s["metrics"]["overall"]
        out.append(f"- Spider {s['split']} ({o['n']} q): official EX {pct(o['official_ex'])}"
                   + (f", test-suite {pct(o.get('official_ts'))}" if "official_ts" in o else ""))
    return out


def model_table(groups) -> list[str]:
    models = sorted({k[3] for k in groups})
    if len(models) < 2:
        return ["(only one model evaluated so far)"]
    out = ["| Question set @ database | Configuration | " + " | ".join(models) + " |", "|" + "---|" * (len(models) + 2)]
    keys = sorted({(k[0], k[1], k[2]) for k in groups})
    for s, d, c in keys:
        cells = []
        for m in models:
            g = groups.get((s, d, c, m))
            if g:
                k, n = ex_of(g[0][1])
                o = g[0][0]["metrics"]["overall"]
                cells.append(f"{fmt_ci(k, n)}, {o['avg_latency_ms'] / 1000:.1f}s, ${o['cost_per_query_usd']:.4f}")
            else:
                cells.append("–")
        if sum(c != "–" for c in cells) >= 2:
            out.append(f"| {s} @ {d} | {CONFIG_LABEL.get(c, c)} | " + " | ".join(cells) + " |")
    return out


def build_sections() -> dict[str, list[str]]:
    groups, oracle = load_runs()
    model = settings.llm_model
    if groups and not any(k[3] == model for k in groups):
        model = max({k[3] for k in groups}, key=lambda m: sum(k[3] == m for k in groups))
    sel = FINAL / "retrieval_select.csv"
    return {
        "setup": [f"Main model: `{model}`. Reference date for relative dates: {settings.today}. "
                  f"Configurations frozen in `eval/configs.py`."],
        "main_test15": main_table(groups, "test", "ecommerce15", model),
        "paired_test15": paired_table(groups, "test", "ecommerce15", model),
        "main_test235": main_table(groups, "test", "enterprise235", model),
        "paired_test235": paired_table(groups, "test", "enterprise235", model),
        "main_enterprise": main_table(groups, "enterprise", "enterprise235", model),
        "paired_enterprise": paired_table(groups, "enterprise", "enterprise235", model),
        "dev_gap": gap_table(groups, model),
        "dev15": main_table(groups, "dev", "ecommerce15", model),
        "spider": spider_table(),
        "paired_spider": paired_spider_table(),
        "pooled": csv_table(FINAL / "spider_pooled_retrieval.csv",
                            ["config", "n", "join_recall", "top_anchor_right_db", "avg_tables", "avg_tokens",
                             "jr_easy", "jr_medium", "jr_hard", "jr_extra"]),
        "retrieval_select": csv_table(sel, ["schema", "config", "n", "join_recall", "table_recall", "ntables", "tokens"],
                                      filt=lambda r: r["stage"] == "select-dev" and r["group"] == "all"),
        "retrieval_heldout": csv_table(sel, ["schema", "config", "n", "join_recall", "table_recall", "ntables", "tokens"],
                                       filt=lambda r: r["stage"] == "heldout" and r["group"] == "all"),
        "errors": errors_table(),
        "models": model_table(groups),
        "oracle": oracle_lines(oracle),
    }


TITLES = {
    "setup": "Setup", "main_test15": "Held-out test questions, 15-table database",
    "paired_test15": "Paired tests, test @ 15 tables", "main_test235": "Held-out test questions, 235-table enterprise database",
    "paired_test235": "Paired tests, test @ 235 tables", "main_enterprise": "Enterprise questions (traps, overlaps, department tables)",
    "paired_enterprise": "Paired tests, enterprise questions", "dev_gap": "Development vs held-out accuracy",
    "dev15": "Development set (used for tuning), 15-table database", "spider": "Spider 1.0 (official metrics)",
    "paired_spider": "Paired tests, Spider",
    "pooled": "Retrieval over all 206 Spider databases pooled (~1,000 real tables)",
    "retrieval_select": "Retrieval selection on the dev set", "retrieval_heldout": "Retrieval on held-out questions",
    "errors": "Failure categories (automatic, repeat 1)", "models": "Model comparison", "oracle": "Harness self-tests (gold SQL as generator)",
}


def main():
    sec = build_sections()
    lines = ["# Final evaluation summary (auto-generated by eval/final_report.py)", ""]
    for k, v in sec.items():
        lines += [f"## {TITLES[k]}", ""] + v + [""]
    FINAL.mkdir(parents=True, exist_ok=True)
    (FINAL / "summary.md").write_text("\n".join(lines))
    doc = ROOT / "docs" / "final_report.md"
    if doc.exists():
        text = doc.read_text()
        for k, v in sec.items():
            # replace only the text between this block's own markers ([^<]|<(?!!-- /AUTO)) never crosses a marker
            text = re.sub(rf"(<!-- AUTO:{k} -->\n)(?:(?!<!-- /AUTO -->).)*?(<!-- /AUTO -->)",
                          lambda m: m.group(1) + "\n".join(v) + "\n" + m.group(2), text, flags=re.S)
        doc.write_text(text)
    print("\n".join(lines))


if __name__ == "__main__":
    main()
