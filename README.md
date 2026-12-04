# Smart Database Assistant

Ask a database a question in English and get back safe, read-only SQL, the answer table, a short summary and a chart.

GenAI course project by Gurleen Kaur, Ananya Agarwal and Harindham Sharma.
Final report: [`docs/final_report.md`](docs/final_report.md), with a NeurIPS-format version in `docs/neurips/`.

## Results at a glance

Main evaluation: **Spider 1.0**, a public text-to-SQL benchmark. We used 300 test questions and 200 dev questions,
sampled across its difficulty levels. Each system was run once with Gemini 3.5 Flash-Lite.

| Spider 1.0 | Full schema (baseline) | Our system (schema retrieval) |
|---|---|---|
| Test, execution accuracy (300 questions) | 87.3% [83–91] | **87.0%** [83–90] |
| Dev, execution accuracy (200 questions) | 86.0% [81–90] | **85.5%** [80–90] |
| Dev, test-suite accuracy | 79.5% | 78.0% |
| Average prompt tokens (test) | 838 | **768** |

Brackets show 95% confidence intervals.

**What this shows**

* **Accuracy:** no significant difference between the two systems. They disagree on 5 of 300 test questions and
  1 of 200 dev questions (exact McNemar *p* = 1.0 for both).
* **Prompt size:** retrieval makes prompts 8–11% shorter.
* **Missing tables:** none. Retrieval found every table needed for all 500 questions. Spider databases are small, so
  this test cannot show whether retrieval improves accuracy on large databases.
* **Large catalogue:** with all 206 Spider databases combined (1,053 tables), retrieval found every needed table for
  **88.7%** of test questions, against 84.3% with the Milestone 3 settings. No SQL was generated in this test.
* **Wrong answers:** we read all 39 wrong test answers. 11 have questionable reference SQL, 9 return different
  columns, 7 are model errors or different readings, 5 are ties at a `LIMIT`, 5 are correct rows that the official
  scorer rejects because it removes `DISTINCT`, and 2 have no SQL. These labels were assigned by an AI assistant.

**Secondary results on our own synthetic databases** (questions written by an AI assistant; see Limitations):

| Database and questions | Full schema | Our system |
|---|---|---|
| 15 tables, 71 answerable questions | 88.7% | 91.5% (*p* = 0.50) |
| 235 tables populated with data, same questions | not run | 88.7% |
| 235 tables, schema-only padding, 51 development questions (Milestone 3) | 82.4%, 20,132 tokens | 86.3%, 1,463 tokens (*p* = 0.50) |

On the padded 235-table schema, retrieval used about 14× fewer prompt tokens.

## How it works

```
question ─► schema retrieval ─────────────────────────► SQL generation ─► guardrails ─► execute ─► answer
            │ hybrid dense+BM25 → top-k anchor tables   │ Gemini / Claude │ sqlglot     │ read-only txn
            │ + glossary, value index, name matching    │ (prompt v2)     │ AST checks  │ timeout, row cap
            │ + join-path completion (FK-graph Steiner) │                 │             │
            └───────────── widen context on miss ◄──────┴──── repair loop (≤2) ◄────────┘
```

1. **Retrieve tables** (`sda/retrieval.py`). Each table is described by its name, comment, columns and join partners.
   Two searches rank the tables: by meaning (bge-small embeddings) and by keywords (BM25). Reciprocal rank fusion
   merges the rankings, and the top 6 become *anchor* tables. Three signals can add more:
   * **Value index:** a stored value such as "Laptops" in the question points to its table.
   * **Table-name matching:** "purchase orders" points to `purchase_orders`, not `orders`.
   * **Business glossary:** "revenue" points to its source tables. It is specific to our e-commerce data and is off
     for Spider.
2. **Complete joins** (`sda/graph.py`). Tables are connected through the foreign-key graph. If the anchors are not
   directly connected, the cheapest connecting tables are added (an approximate Steiner tree).
3. **Generate SQL** (`sda/prompts.py`, `sda/llm.py`). Gemini or Claude receives the question and only the selected
   schema. Spider uses a database-neutral prompt (`generic`); our own databases use prompt `v2`.
4. **Guardrails** (`sda/guardrails.py`). The SQL is parsed with sqlglot. Only one read-only `SELECT` is allowed.
   Writes, schema changes, locks, blocked functions, system catalogs and unknown tables or columns are rejected.
   A separate test blocked 34 of 34 attack queries.
5. **Run and repair** (`sda/pipeline.py`). The query runs in a read-only transaction with a timeout and a row limit.
   Errors go back to the model for up to two repairs. If a table is missing or the model refuses, the context is
   widened once, except for requests to change data.

Follow-up questions also receive the previous question and its SQL. In the chat app, the model can ask a clarifying
question about an ambiguous term.

**Full-schema baseline:** skips steps 1 and 2 and puts every table in the prompt. Everything else is the same.

### Evidence behind the design

The design choices come from a retrieval ablation on 51 development questions. *JoinRecall* is the share of
questions for which all tables needed by the reference SQL were retrieved.

| Retrieval | JoinRecall, 15 tables | JoinRecall, 235 tables | Tokens at 235 |
|---|---|---|---|
| BM25, top 4 | 78.4% | 62.7% | 387 |
| Hybrid, top 4 | 82.4% | 56.9% | 370 |
| Hybrid + join-path completion | 86.3% | 76.5% | 555 |
| + glossary | 98.0% | 90.2% | 582 |
| Hybrid + all foreign-key neighbours (rejected) | 98.0% | 90.2% | 2,107 |
| Final settings (k = 6, value index, name matching) | 100.0% | 98.0% | 747 |

* Join-path completion and the glossary give most of the gain.
* Adding every neighbour gives the same coverage as join-path completion plus the glossary, but needs 3.6× the tokens.
* Hybrid search beats BM25 at 15 tables but not at 235. We did not show that it is the best choice once the later
  steps are added.
* These questions were also used for tuning.

## Quick start

Requirements: Python 3.12 and PostgreSQL. Spider runs use SQLite and do not need Postgres.

```bash
make setup                      # create .venv, install requirements, copy .env.example to .env
```

In `.env`, set an API key and a model:

```bash
GEMINI_API_KEY=...              # or ANTHROPIC_API_KEY=...
SDA_MODEL=gemini-3.5-flash-lite # `python -m sda.llm` lists available model ids
```

`.env` is git-ignored, so keep your keys there only.

**Chat with the e-commerce demo database:**

```bash
createdb sda_ecommerce          # local Postgres; the default DATABASE_URL points to it
make db                         # 15-table schema with ~110k rows of synthetic data
make app                        # web chat (Streamlit)
python -m sda.cli "Which 5 products had the highest revenue last month?"   # or the terminal
```

Run `make test` for the unit tests (18 tests).

## Reproducing the Spider results

```bash
make spider-data                # Spider 1.0 + official test-suite databases, ~7 GB, into $SDA_SPIDER_DIR
make final-spider               # 4 runs: dev and test, full schema and our system (~1,300 LLM calls)
make final-report               # tables -> results/final/summary.md and docs/final_report.md
```

`SPIDER_DEV=0 SPIDER_TEST=0 make final-spider` uses all 1,034 dev and 2,147 test questions instead of the samples.

* **Interrupted runs:** model replies are cached in `$SDA_CACHE_DIR/llm_cache.sqlite`. If a run stops, for example
  at the Gemini free-tier limit of 500 requests a day, run the same command again. Finished questions are not sent
  again.
* **Pacing:** free-tier calls are paced at 14 requests per minute. Set `SDA_GEMINI_RPM=0` for a paid key.
* **Scoring checks:** `make final-check` scores the reference SQL itself, with no API key. It must give 100%. Spider's
  unmodified scoring script gives 98.0% on the test sample because it replaces the text "value" with "1" in
  predictions. We therefore call its comparison function per question, without that replacement.
* **Large files outside the repo:** set `SDA_SPIDER_DIR` and `SDA_CACHE_DIR` in `.env` (for example under
  `~/sda-data/`), especially if the repo is in an iCloud- or Dropbox-synced folder.

Other targets:

| Command | What it runs |
|---|---|
| `make final-retrieval` | Retrieval experiments, including pooled Spider (no API key) |
| `make enterprise gold` | Build the 235-table database and validate the synthetic question sets |
| `make final-p1`, `final-p2`, `final-models` | Synthetic-database runs, repeats and a second model (mostly not run) |
| `make supabase` | Deploy to Supabase with a read-only role |
| `make retrieval guardrails oracle eval-* report` | Milestone 3 experiments |

## Where the results are

| What | Where |
|---|---|
| All final tables | `results/final/summary.md` |
| Spider runs: scores, every question and the SQL generated | `results/final/spider/` |
| Spider official scoring-script output | `results/final/spider/*.official.txt` |
| The 39 wrong Spider test answers, with labels | `results/final/review/spider_test300_final_failures.csv` |
| Retrieval over pooled Spider | `results/final/spider_pooled_retrieval.csv` |
| Synthetic-database runs | `results/final/runs/` |
| Milestone 3 results | `results/summary.md`, `results/runs/`, `results/retrieval_grid.csv` |

Spider file names read `spider-<split><n>__<system>__<model>__r<run>`:

* `<split><n>`: `dev200` or `test300`.
* `<system>`: `full` is the baseline; `final` is our system.
* `<model>`: `oracle` instead of a model name marks a scoring check that uses the reference SQL, not a real score.

Each run has five files: `.summary.json` holds the scores (`official_ex` is execution accuracy), and `.jsonl` holds
one line per question.

## Project layout

| Path | What |
|---|---|
| `sda/` | The system: schema reading, retrieval, join graph, prompts, model clients, guardrails, pipeline, CLI |
| `app/streamlit_app.py` | Web chat, with a user-study mode |
| `data/` | 15-table schema and data generator, 235-table database builder, Supabase deployment |
| `eval/spider/` | Spider runner, official evaluator (vendored, Apache-2.0), pooled-retrieval experiment |
| `eval/gold/` | Synthetic question sets: development (63), test (81), 235-table (40) |
| `eval/configs.py` | Fixed system configurations used in the final evaluation |
| `eval/` (other files) | Evaluation runner, statistics, failure analysis, report generator |
| `study/` | User-study protocol, tasks and questionnaire (no results yet) |
| `tests/` | Unit tests |
| `docs/` | Final report, NeurIPS paper source, Milestone 3 report |

## Limitations

* **Large databases:** Spider's databases are small. We have no model comparison on a large real database. The
  full-schema baseline was not run on the populated 235-table database.
* **Runs and samples:** each system was run once, with one model, on sampled questions. Small differences cannot be
  detected.
* **AI-written material:** an AI assistant (Claude) wrote much of the code, the 81 synthetic test questions and their
  reference SQL, and the Spider failure labels. No independent human review of these is reported.
* **Training data:** Spider is public, so the model may have seen it in training.
* **Usability:** there are no user-study results, so we make no claims about non-technical users.
