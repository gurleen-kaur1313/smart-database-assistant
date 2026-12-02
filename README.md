# Smart Database Assistant

Natural-language questions → safe, read-only SQL → answer table, one-line summary and a chart.
GenAI course project (Gurleen Kaur, Ananya Agarwal, Harindham Sharma).

```
question ─► schema retrieval ─────────────────────────► SQL generation ─► guardrails ─► execute ─► answer
            │ hybrid dense+BM25 → top-k anchor tables   │ Gemini / Claude │ sqlglot     │ read-only txn
            │ + glossary, value index, name matching    │ (prompt v2)     │ AST checks  │ timeout, row cap
            │ + join-path completion (FK-graph Steiner) │                 │             │
            └───────────── widen context on miss ◄──────┴──── repair loop (≤2) ◄────────┘
```

## Layout

| Path | What |
|---|---|
| `sda/schema.py` | Introspection (Postgres/Supabase + SQLite), prompt DDL, retrieval documents, value index |
| `sda/graph.py` | FK graph, approximate Steiner tree (join-path completion), score-aware variant |
| `sda/retrieval.py` | Dense (bge-small) / BM25 / hybrid table scoring, glossary, value and table-name linking, expansion |
| `sda/prompts.py` | Prompt versions: `m3` (Milestone 3), `v2` (final), `generic` (Spider) |
| `sda/guardrails.py` | Read-only enforcement, injection blocking, hallucinated table/column detection |
| `sda/pipeline.py` | Retrieve → generate → validate → execute → repair (+ clarify, follow-ups), JSONL trace |
| `sda/llm.py` | Gemini and Claude clients, disk cache of responses (resumable runs, repeats) |
| `sda/cli.py`, `app/streamlit_app.py` | Terminal and web chat (web: user-study mode) |
| `data/schema.sql`, `data/seed.py` | 15-table e-commerce schema + deterministic synthetic data (~110k rows) |
| `data/enterprise.py` | **Real 235-table enterprise database** (populated, 299 FKs, overlap tables) |
| `data/distractors.py` | Milestone 3 schema-only distractor tables (kept for the M3 experiments) |
| `data/deploy_supabase.py` | Deploy to Supabase into a dedicated schema with a read-only role |
| `eval/gold/` | `gold_ecommerce` = **dev** (63), `gold_test` = **held-out test** (81), `gold_enterprise` (40) |
| `eval/configs.py` | **Frozen** configurations for the final evaluation (`full`, `final`, `topk`, `m3`, `full_m3`) |
| `eval/run_eval.py` | End-to-end runs: relaxed + strict EX, valid SQL, safe refusal, trajectory, tokens, cost |
| `eval/retrieval_select.py` | Retrieval configuration chosen on dev, measured once on held-out questions |
| `eval/spider/` | Spider 1.0 dev/test runner, vendored **official evaluator**, pooled ~1,000-table retrieval |
| `eval/stats.py`, `eval/final_report.py` | Wilson CIs, McNemar, repeats, κ; all result tables → `results/final/summary.md`, `docs/final_report.md` |
| `eval/error_analysis.py` | Failure categories + two-annotator review sheets |
| `study/`, `eval/user_study.py` | User-study protocol, tasks, questionnaire, analysis |

## Quick start

```bash
make setup                      # venv + deps, creates .env from .env.example
createdb sda_ecommerce          # local Postgres (or deploy to Supabase: make supabase)
make db enterprise gold test    # 15-table DB, 235-table enterprise DB, validate all gold sets, unit tests
# put GEMINI_API_KEY in .env (SDA_MODEL=gemini-3.5-flash-lite) or ANTHROPIC_API_KEY (SDA_MODEL=claude-...)
make app                        # chat UI
```

## Final evaluation

```bash
make spider-data                # Spider 1.0 + official test-suite DBs (~7 GB) into $SDA_SPIDER_DIR
make final-check                # no API key: gold validation, unit tests, harness self-tests (must be 100%)
make final-retrieval            # no API key: retrieval selection (dev) + held-out + pooled Spider
make final-p1                   # repeat 1 of all held-out comparisons      (~1,450 LLM calls)
make final-spider               # Spider dev 200 + test 300, full vs RAG     (~1,300 LLM calls)
make final-p2                   # repeats 2 and 3                           (~1,750 LLM calls)
make final-models MODEL2=...    # optional second model                     (~400 LLM calls)
make final-report               # failure categories, review sheets, all tables
```

* **Held-out discipline.** The 63 Milestone 3 questions are the dev set. Configurations in `eval/configs.py` were
  frozen before any LLM run on the test or enterprise questions; do not tune on those sets. Those questions were
  written by an AI assistant that knew the method (see Limitations in `docs/final_report.md`), so **Spider is the
  main accuracy result** and the synthetic sets are secondary. A changed method gets
  a new configuration name and is reported as post-hoc.
* **Resumable.** LLM responses are cached in `$SDA_CACHE_DIR/llm_cache.sqlite`. If a run stops (e.g. the Gemini
  free-tier daily quota), run the same target again; only missing calls are made. `--repeat r` makes fresh calls.
  Gemini free tier is paced at 14 requests/min (`SDA_GEMINI_RPM`, 0 = off for a paid key).
* **Dates.** Data runs to 2026-11-15. Relative dates ("last month") use the reference date `SDA_TODAY`
  (default 2026-11-16): `CURRENT_DATE`/`NOW()` are pinned at execution for gold and predicted SQL alike.
* **Scoring.** Relaxed EX: every gold column must appear among the predicted columns; rows compared as a multiset
  (as a list when order matters); numbers at 2 decimals. Strict EX: exactly the gold columns. Spider: the official
  comparison per question (and test-suite accuracy on dev); the official script's own figure is kept as a
  cross-check (it rewrites the substring "value" in predictions, see `eval/spider/run_spider.py`).
* **Large data outside the repo.** Set `SDA_SPIDER_DIR` and `SDA_CACHE_DIR` in `.env` (e.g. `~/sda-data/...`),
  especially if the repo is in an iCloud/Dropbox-synced folder.

Milestone 3 experiments (`make retrieval guardrails oracle eval-* report`) are kept; their outputs are in
`results/` and `results/summary.md`; final-evaluation outputs are in `results/final/`.
