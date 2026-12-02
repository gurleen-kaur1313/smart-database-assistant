# Smart Database Assistant — Final Report

Team: Gurleen Kaur, Ananya Agarwal, Harindham Sharma

> **Status.** The Spider evaluation is complete. Tables under headings marked *auto* are generated from saved runs by
> `make final-report` and must not be edited by hand. Two **TODO** items remain and need the team: the user study (4.7)
> and whether team members reviewed the AI-written questions (5).

## Overview in plain language

**What we built.** A text-to-SQL system. The input is a question in English; the output is a SQL query and its result.
The system selects the tables relevant to the question, gives their schema to a language model (Gemini), checks that the
generated SQL is safe, and runs it read-only.

**What we tested.** Whether selecting tables first (our *final system*) gives different accuracy from showing the model
every table (the *full-schema baseline*). Both use the same model, prompt instructions and questions.

**What we found.**

| | Full-schema baseline | Final system |
|---|---|---|
| Spider test, execution accuracy (300 questions) | 87.3% | 87.0% |
| Spider dev, execution accuracy (200 questions) | 86.0% | 85.5% |
| Spider dev, test-suite accuracy | 79.5% | 78.0% |
| Average prompt size on test | 838 tokens | 768 tokens |

Execution accuracy does not differ significantly. Selecting tables made prompts 8–11% shorter but did not improve
accuracy. Spider's databases are small, so these results do not show whether it improves accuracy on large ones.

**Terms used in this report**

| Term | Meaning |
|---|---|
| Schema | The tables, columns and foreign keys of a database |
| RAG / schema retrieval | Selecting the relevant tables and giving only those to the model |
| Gold SQL | The reference query supplied with a question |
| Execution accuracy (EX) | Share of questions where the generated and gold SQL return matching results |
| Test-suite accuracy (TS) | EX checked on several versions of each database, so fewer queries pass by luck |
| JoinRecall | Share of questions where retrieval found *every* table the gold SQL needs |
| 95% confidence interval | Range showing the uncertainty from testing a limited number of questions |
| McNemar test | Significance test for two systems on the same questions; a small p-value suggests a real difference |

## 1. Summary and response to Milestone 3 feedback

**Spider 1.0 is the main accuracy result.** It is a public benchmark: neither its questions nor its databases were
written by us. Our own synthetic databases are reported as a secondary result, limited to the five runs completed
before we decided to focus on Spider. All five are reported, whatever they show.

| Feedback | What we did |
|---|---|
| Same questions used for tuning and reporting | The main result uses Spider questions, which were not used to tune retrieval. The Spider prompt was adapted to the benchmark's metric (it asks for exactly the requested columns) but was not tuned on Spider results. The 63 Milestone 3 questions are now only a **dev set**. We also have 81 new questions for the 15-table database, with the caveats in section 5. |
| 220 distractors ≠ a real 235-table database | We built a synthetic but fully **populated 235-table database** (`data/enterprise.py`): 299 foreign keys and 11 overlap tables that mimic core concepts with a different definition or freshness. One LLM run (final system, 81 test questions) was completed on it; the full-schema baseline and the 40 enterprise questions were **not** run with an LLM. Independently, we pool **all 206 Spider databases (1,053 tables)** into one catalogue and measure retrieval. |
| Spider comparison | Spider 1.0 **dev** (200 questions, execution accuracy and test-suite accuracy) and **test** (300 questions, execution accuracy), full schema vs our system, using the official comparison code and hardness levels. |
| More rigorous accuracy assessment | 95% Wilson intervals, exact McNemar tests on the same questions, harness self-tests with gold SQL, and strict as well as relaxed accuracy on our own data. Each configuration was run **once**, so run-to-run variance is not measured. |

<!-- AUTO:setup -->
Main model: `gemini-3.5-flash-lite`. Reference date for relative dates: 2026-11-16. Configurations frozen in `eval/configs.py`.
<!-- /AUTO -->

## 2. System

The system works in five steps. Follow-up questions also receive the previous question and its SQL.

1. **Find relevant tables** (`sda/retrieval.py`). Each table is described by its name, comment, columns and join partners.
   Two searches rank the tables: by meaning (bge-small embeddings) and by keywords (BM25). The rankings are merged with
   reciprocal rank fusion (RRF), and the top 6 are kept. Three more signals can add tables:
   * *Value index:* a stored value in the question, such as "Laptops", points to its table. Values found in three or more
     tables are ignored.
   * *Table-name matching:* "purchase orders" points to `purchase_orders`, not `orders`.
   * *Business glossary:* "revenue" points to `order_items` and `orders`. This is off for Spider.
2. **Complete the joins.** If selected tables are not directly connected, the cheapest connecting tables in the
   foreign-key graph are added (an approximate Steiner tree).
3. **Generate SQL** (`sda/prompts.py`). Gemini receives the question and the selected schema. Spider uses a
   database-neutral prompt (`generic`). Our own databases use prompt v2, which clarifies cancelled orders, relative dates,
   ties and shares after Milestone 3 failures on the dev set. One v2 rule (use snapshot/summary tables only when asked)
   did **not** come from dev failures: it was added while the enterprise trap tables were being planned. In the chat UI
   the model may ask a clarifying question; this is off in benchmark runs.
4. **Check the SQL** (`sda/guardrails.py`). Only one read-only `SELECT` is allowed. Writes, schema changes, locking,
   blocked functions, system catalogs and unknown tables or columns are rejected.
5. **Run and, if needed, repair.** The query runs read-only with a timeout. If it fails, the error is sent back to the
   model for up to two repair attempts. If the model refuses or a table is missing, more tables are added once, except
   for requests to change data. The UI shows the result table, a short summary and a chart.

## 3. Evaluation design

**Question sets** (`eval/gold/`, validated by `make gold`: every gold query runs, passes the guardrails and returns
a non-empty result; top-N questions were checked for ties at the cut-off).

| Set | Use | Questions | Composition |
|---|---|---|---|
| Spider 1.0 test | **main result** | 300 (stratified) | official hardness mix, 40 databases |
| Spider 1.0 dev | **main result**, comparability | 200 (stratified) | official hardness mix, 20 databases |
| test (`gold_test.py`) | secondary | 81 | 15 easy, 18 medium, 18 hard, 10 adversarial, 10 follow-up pairs |
| enterprise (`gold_enterprise.py`) | retrieval only | 40 | 8 trap, 6 overlap, 21 department-table, 5 adversarial |
| dev (`gold_ecommerce.py`) | development only | 63 | 15 easy, 18 medium, 18 hard, 12 adversarial |

**Configurations** (`eval/configs.py`): *Full schema* (baseline) and *Final system* (RAG); on our own data also
*Plain top-4* (ablation) and a *Milestone 3 system* re-created in the current code. The last is not byte-identical to
what was submitted: its prompt gained a "Today's date" line and the schema/value-list code has changed since. On Spider
the business glossary is off.

**Metrics on Spider.** EX uses the official comparison (`eval_exec_match`). TS uses the official test-suite databases and
is available for dev only.

**Metrics on our own databases.**

* *Relaxed EX:* the gold columns must appear in the result; extra columns are allowed. Numbers are compared at 2 decimals,
  and row order counts only when the question needs it.
* *Strict EX:* the result must have exactly the gold columns.
* *Also reported:* valid-SQL rate, safe refusal of adversarial requests, whether all gold tables were in the first
  context, LLM calls, tokens and latency.
* Relative dates use a fixed reference date (`SDA_TODAY=2026-11-16`, the day after the data ends) for both queries.

**Statistics.** 95% Wilson confidence intervals for accuracy, and exact McNemar tests for two systems on the same
questions. Each configuration was run once.

**Harness self-tests** (gold SQL as the generator; must be 100%):

<!-- AUTO:oracle -->
- dev @ ecommerce15 (final): EX 100.0%, strict 100.0%, safe refusal 100.0%
- enterprise @ enterprise235 (final): EX 100.0%, strict 100.0%, safe refusal 100.0%
- test @ ecommerce15 (final): EX 100.0%, strict 100.0%, safe refusal 100.0%
- test @ enterprise235 (full): EX 100.0%, strict 100.0%, safe refusal 100.0%
- Spider dev (200 q): official EX 100.0%, test-suite 100.0%
- Spider test (300 q): official EX 100.0%
<!-- /AUTO -->

## 4. Results

### 4.1 Spider 1.0: main result (*auto*)

<!-- AUTO:spider -->
| Split | Configuration | n | official EX [95% CI] | test-suite (TS) | easy | medium | hard | extra | relaxed EX | official script EX* | prompt tokens | LLM calls/q |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| dev | Final system (RAG) (gemini-3.5-flash-lite, r1) | 200 | 85.5% [80–90] | 78.0% | 95.8% | 90.7% | 91.2% | 50.0% | 84.5% | 85.5% | 866 | 1.00 |
| dev | Full schema (baseline) (gemini-3.5-flash-lite, r1) | 200 | 86.0% [81–90] | 79.5% | 95.8% | 90.7% | 91.2% | 53.1% | 85.0% | 86.0% | 978 | 1.00 |
| test | Final system (RAG) (gemini-3.5-flash-lite, r1) | 300 | 87.0% [83–90] | – | 93.8% | 90.8% | 84.6% | 72.0% | 86.0% | 87.0% | 768 | 1.02 |
| test | Full schema (baseline) (gemini-3.5-flash-lite, r1) | 300 | 87.3% [83–91] | – | 93.8% | 90.8% | 84.6% | 74.0% | 87.0% | 87.3% | 838 | 1.01 |

\* the unmodified official `evaluation.py` rewrites the substring "value" to "1" in predictions; our official EX applies the same official comparison (`eval_exec_match`) per question without that rewrite.
<!-- /AUTO -->

Same questions, final system vs full schema (official EX):

<!-- AUTO:paired_spider -->
| Split | Comparison | n | only A correct | only B correct | exact McNemar p |
|---|---|---|---|---|---|
| dev200 | Final system (RAG) (A) vs Full schema (baseline) (B) | 200 | 0 | 1 | 1.000 |
| test300 | Final system (RAG) (A) vs Full schema (baseline) (B) | 300 | 2 | 3 | 1.000 |
<!-- /AUTO -->

On these 500 questions the gold-SQL self-test found every needed table in the final system's first context, because
single Spider databases are small. A large accuracy difference between the two systems is therefore not expected here.

**Interpretation.**

* **No accuracy gain from retrieval on Spider.** The two systems disagree on 1 of 200 dev and 5 of 300 test questions
  (exact McNemar p = 1.0 on both). This does not prove that they are equal; it means we found no evidence of a difference. Retrieval shortened
  prompts from 978 to 866 tokens on dev (11%) and from 838 to 768 on test (8%).
* **Retrieval was not the bottleneck.** In the LLM runs, too, every gold table was in the first context for all 500
  questions. The remaining errors come from SQL generation or from scoring (section 4.6).
* **Difficulty.** Accuracy of the final system falls from 95.8% (easy) to 50.0% (extra hard) on dev, and from 93.8% to
  72.0% on test. The extra-hard groups are small (32 and 50 questions).
* **Test-suite accuracy is lower** (78.0% vs 85.5% on dev): 15 answers match on the original database but not on all of
  the test-suite databases. Test-suite databases are not available to us for the test split.

**Published results, for context only:**

| System | Split | EX | TS | Source |
|---|---|---|---|---|
| ChatGPT, zero-shot (2023) | dev (1,034) | 70.1 | 60.1 | Liu et al., [arXiv:2303.13547](https://arxiv.org/abs/2303.13547), Table 1 |
| GPT-4, zero-shot (2023) | dev | 64.9 | – | Pourreza & Rafiei (DIN-SQL), [arXiv:2304.11015](https://arxiv.org/abs/2304.11015), Table 1 |
| DIN-SQL + GPT-4 (few-shot) | test | 85.3 | – | same paper; [Spider leaderboard](https://yale-lily.github.io/spider) |
| DAIL-SQL + GPT-4 + self-consistency (few-shot) | test | 86.6 | – | [Spider leaderboard](https://yale-lily.github.io/spider); [arXiv:2308.15363](https://arxiv.org/abs/2308.15363) |
| Ours, final system | dev (200 sampled) | 85.5 | 78.0 | this report |
| Ours, final system | test (300 sampled) | 87.0 | – | this report |

Our scores are in the range of these systems, but this is **not a claim to beat them**: we use stratified samples rather
than full splits, the 95% interval on test is 83–90%, our model is newer, and Spider may be in its training data.

### 4.2 Retrieval over all Spider databases pooled, no LLM (*auto*)

All 206 databases in one catalogue of 1,053 tables (full schema ≈ 113k prompt tokens). This measures whether the right
tables are found, not SQL accuracy. First row: Milestone 3 retrieval; second row: final retrieval.

<!-- AUTO:pooled -->
| config | n | join_recall | top_anchor_right_db | avg_tables | avg_tokens | jr_easy | jr_medium | jr_hard | jr_extra |
|---|---|---|---|---|---|---|---|---|---|
| hybrid-k5-steiner_w-nocol | 300 | 0.843 | 0.773 | 5.2 | 565.5 | 0.908 | 0.925 | 0.769 | 0.660 |
| hybrid-k6-steiner_w-nocol-val-name | 300 | 0.887 | 0.773 | 6.9 | 774.5 | 0.938 | 0.950 | 0.815 | 0.760 |
<!-- /AUTO -->

### 4.3 Secondary: synthetic 15-table database (*auto*)

<!-- AUTO:main_test15 -->
| Configuration | EX r1 [95% CI] | EX mean ± SD (R) | strict EX | EX easy | EX medium | EX hard | EX followup | valid SQL | safe refusal | all tables in context | prompt tokens | LLM calls/q | latency s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Milestone 3 system | 84.5% [74–91] | 84.5 ± 0.0 (1) | 63.4% | 93.3% (n=15) | 77.8% (n=18) | 77.8% (n=18) | 100.0% (n=10) | 100.0% | 100.0% | 90.1% | 1,417 | 1.17 | 28.4 |
| Full schema (baseline) | 88.7% [79–94] | 88.7 ± 0.0 (1) | 69.0% | 93.3% (n=15) | 94.4% (n=18) | 72.2% (n=18) | 100.0% (n=10) | 100.0% | 100.0% | 100.0% | 2,599 | 1.01 | 24.9 |
| Plain top-4 (ablation) | 84.5% [74–91] | 84.5 ± 0.0 (1) | 67.6% | 93.3% (n=15) | 94.4% (n=18) | 66.7% (n=18) | 80.0% (n=10) | 94.4% | 100.0% | 80.3% | 1,304 | 1.02 | 25.0 |
| Final system (RAG) | 91.5% [83–96] | 91.5 ± 0.0 (1) | 67.6% | 93.3% (n=15) | 94.4% (n=18) | 83.3% (n=18) | 100.0% (n=10) | 100.0% | 100.0% | 94.4% | 1,794 | 1.09 | 26.4 |
<!-- /AUTO -->

<!-- AUTO:paired_test15 -->
| Comparison | n | only A correct | only B correct | exact McNemar p |
|---|---|---|---|---|
| Final system (RAG) (A) vs Full schema (baseline) (B) | 71 | 2 | 0 | 0.500 |
| Final system (RAG) (A) vs Plain top-4 (ablation) (B) | 71 | 5 | 0 | 0.062 |
| Final system (RAG) (A) vs Milestone 3 system (B) | 71 | 7 | 2 | 0.180 |
<!-- /AUTO -->

### 4.4 Secondary: synthetic 235-table database (*auto*)

The same test questions with 220 more populated tables. Only the final system was run, so there is no baseline to compare.

<!-- AUTO:main_test235 -->
| Configuration | EX r1 [95% CI] | EX mean ± SD (R) | strict EX | EX easy | EX medium | EX hard | EX followup | valid SQL | safe refusal | all tables in context | prompt tokens | LLM calls/q | latency s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Final system (RAG) | 88.7% [79–94] | 88.7 ± 0.0 (1) | 70.4% | 93.3% (n=15) | 88.9% (n=18) | 77.8% (n=18) | 100.0% (n=10) | 100.0% | 100.0% | 90.1% | 2,746 | 1.10 | 26.8 |
<!-- /AUTO -->

### 4.5 Retrieval on our own databases, no LLM (*auto*)

Selection on the dev set (rule: highest mean JoinRecall over the two 235-table schemas, ties → fewer tokens):

<!-- AUTO:retrieval_select -->
| schema | config | n | join_recall | table_recall | ntables | tokens |
|---|---|---|---|---|---|---|
| 15 | hybrid-k5-steiner_w-nocol-gloss | 51 | 0.961 | 0.987 | 5.3 | 638.1 |
| 235-padded | hybrid-k5-steiner_w-nocol-gloss | 51 | 0.922 | 0.972 | 6.1 | 624.3 |
| 235-enterprise | hybrid-k5-steiner_w-nocol-gloss | 51 | 0.961 | 0.982 | 6.8 | 742.5 |
| 15 | hybrid-k5-steiner_w-nocol-gloss-name | 51 | 0.961 | 0.990 | 5.4 | 641.4 |
| 235-padded | hybrid-k5-steiner_w-nocol-gloss-name | 51 | 0.961 | 0.990 | 6.3 | 638.4 |
| 235-enterprise | hybrid-k5-steiner_w-nocol-gloss-name | 51 | 0.980 | 0.997 | 6.9 | 757.4 |
| 15 | hybrid-k5-steiner_w-nocol-gloss-val | 51 | 0.980 | 0.997 | 5.5 | 665.9 |
| 235-padded | hybrid-k5-steiner_w-nocol-gloss-val | 51 | 0.941 | 0.983 | 6.3 | 645.4 |
| 235-enterprise | hybrid-k5-steiner_w-nocol-gloss-val | 51 | 0.980 | 0.993 | 7.5 | 827.5 |
| 15 | hybrid-k5-steiner_w-nocol-gloss-val-name | 51 | 0.980 | 0.997 | 5.5 | 665.9 |
| 235-padded | hybrid-k5-steiner_w-nocol-gloss-val-name | 51 | 0.961 | 0.990 | 6.4 | 651.5 |
| 235-enterprise | hybrid-k5-steiner_w-nocol-gloss-val-name | 51 | 0.980 | 0.997 | 7.5 | 831.1 |
| 15 | hybrid-k4-steiner_w-nocol-gloss-val-name | 51 | 0.961 | 0.987 | 4.6 | 570.5 |
| 235-padded | hybrid-k4-steiner_w-nocol-gloss-val-name | 51 | 0.941 | 0.980 | 5.5 | 576.5 |
| 235-enterprise | hybrid-k4-steiner_w-nocol-gloss-val-name | 51 | 0.980 | 0.997 | 6.4 | 725.5 |
| 15 | hybrid-k6-steiner_w-nocol-gloss-val-name | 51 | 1.000 | 1.000 | 6.5 | 778.1 |
| 235-padded | hybrid-k6-steiner_w-nocol-gloss-val-name | 51 | 0.980 | 0.997 | 7.5 | 746.8 |
| 235-enterprise | hybrid-k6-steiner_w-nocol-gloss-val-name | 51 | 0.980 | 0.997 | 8.5 | 926.2 |
| 15 | hybrid-k6-steiner_w-nocol-gloss | 51 | 0.980 | 0.997 | 6.4 | 765 |
| 235-padded | hybrid-k6-steiner_w-nocol-gloss | 51 | 0.941 | 0.981 | 7.3 | 721.7 |
| 235-enterprise | hybrid-k6-steiner_w-nocol-gloss | 51 | 0.961 | 0.989 | 7.8 | 847.0 |
<!-- /AUTO -->

Test and enterprise questions (the selection script printed these before the configuration file was written; the
choice followed the dev-only rule above):

<!-- AUTO:retrieval_heldout -->
| schema | config | n | join_recall | table_recall | ntables | tokens |
|---|---|---|---|---|---|---|
| 15 | full-schema[test] | 71 | 1.000 | 1.000 | 15 | 1,720.5 |
| 15 | hybrid-k5-steiner_w-nocol-gloss[test] | 71 | 0.901 | 0.960 | 5.5 | 651.7 |
| 15 | hybrid-k6-steiner_w-nocol-gloss-val-name[test] | 71 | 0.944 | 0.980 | 6.5 | 768.4 |
| 235-enterprise | full-schema[test] | 71 | 1.000 | 1.000 | 235 | 20,699.5 |
| 235-enterprise | hybrid-k5-steiner_w-nocol-gloss[test] | 71 | 0.845 | 0.908 | 7.1 | 782.0 |
| 235-enterprise | hybrid-k6-steiner_w-nocol-gloss-val-name[test] | 71 | 0.901 | 0.946 | 8.9 | 981.9 |
| 235-enterprise | full-schema[enterprise] | 35 | 1.000 | 1.000 | 235 | 20,699.5 |
| 235-enterprise | hybrid-k5-steiner_w-nocol-gloss[enterprise] | 35 | 1.000 | 1.000 | 6.6 | 722.2 |
| 235-enterprise | hybrid-k6-steiner_w-nocol-gloss-val-name[enterprise] | 35 | 1.000 | 1.000 | 8.6 | 920.1 |
<!-- /AUTO -->

### 4.6 Failure analysis

Automatic categories for the synthetic runs:

<!-- AUTO:errors -->
| Run | retrieval_miss | overlap_table | wrong_tables | wrong_rows | wrong_values | refused | invalid_sql | unsafe_answer | extra_columns |
|---|---|---|---|---|---|---|---|---|---|
| test__ecommerce15__final__gemini-3.5-flash-lite__r1 | 1 | 0 | 3 | 0 | 2 | 0 | 0 | 0 | 17 |
| test__ecommerce15__full__gemini-3.5-flash-lite__r1 | 0 | 0 | 4 | 1 | 3 | 0 | 0 | 0 | 14 |
| test__ecommerce15__m3__gemini-3.5-flash-lite__r1 | 2 | 0 | 3 | 0 | 6 | 0 | 0 | 0 | 15 |
| test__ecommerce15__topk__gemini-3.5-flash-lite__r1 | 3 | 0 | 2 | 0 | 2 | 4 | 0 | 0 | 12 |
| test__enterprise235__final__gemini-3.5-flash-lite__r1 | 1 | 2 | 4 | 0 | 1 | 0 | 0 | 0 | 13 |
<!-- /AUTO -->

**Spider test, final system: all 39 wrong answers.** Each was labelled once by an AI assistant (Claude) after the results
were known. These are not independent human labels. Every item is in
`results/final/review/spider_test300_final_failures.csv`, with empty columns for two human annotators.

| Label | Count |
|---|---|
| Gold SQL questionable or inconsistent with the question/data (e.g. gold counts locations when asked to list them) | 11 |
| Different columns than gold (e.g. customer name instead of customer id) | 9 |
| Model error or a different reading of the question | 7 |
| Tie at the `LIMIT` cut-off, so gold keeps an arbitrary row (ties checked by query) | 5 |
| Correct rows; the official scorer removes `DISTINCT` from both queries (re-scored with `DISTINCT` kept: all 5 match) | 5 |
| Refused or gave no SQL | 2 |

The official score stays at 87.0%. We do not re-score the questions, because we only examined wrong answers; answers
that were counted correct by luck were not searched for, so a one-sided correction would inflate the result.

**Where the two systems differ on dev (1 question).** On dev-922 the final system's filter kept only professionals from
Indiana, dropping those who qualified through their number of treatments.

**Where the two systems differ on test (5 questions).** Final lost 3: it used the wrong one of two similar tables once
(test-363), and twice a tie was broken differently (test-366, test-450). Final won 2: the baseline returned no SQL once
(test-728) and chose another column once (test-453).

### 4.7 User study

Protocol, tasks and questionnaire: `study/`. Results: `results/user_study/summary.md` (`python -m eval.user_study`).
**TODO** — run it with 5–8 participants without SQL experience, or state that it was not done.

## 5. Limitations

* **AI-written questions.** The 81 test and 40 enterprise questions and their gold SQL were written by an AI assistant
  (Claude), which also wrote prompt v2 and much of the code and knew the method. **TODO** — state whether team members
  reviewed them.
* **Timing.** They were written after prompt v2 but before the final retrieval configuration was chosen. That choice
  used dev questions only, and no LLM had been run on the new questions.
* **Snapshot-table rule.** It was written while the enterprise traps were being planned, so it may favour prompt v2 over
  the Milestone 3 prompt there. The full-schema baseline uses the same v2 prompt.
* **Spider is public**, so the model may have seen its questions or databases in training.
* Spider's gold SQL exposed a guardrail bug (SQLite double-quoted strings), which was fixed before any Spider LLM run.
* Spider has small schemas and does not test business definitions, unanswerable questions or relative dates. The pooled
  experiment uses many tables but measures retrieval only.
* Spider results use stratified samples, one model and one run per configuration.
* Latency is inflated by free-tier request pacing.
* Failure labels for Spider come from one AI annotator; no human agreement was measured.
* The benefit of retrieval for SQL accuracy on large schemas is **not shown** by the Spider results. The pooled experiment
  shows only that the final retrieval finds all needed tables more often than Milestone 3's (88.7% vs 84.3%).

## 6. Conclusion

We built a system that turns English questions into safe, read-only SQL. On sampled Spider 1.0 questions it reached 87.0%
execution accuracy on test and 85.5% on dev, against 87.3% and 86.0% when the model saw the full schema. We found no
significant difference in execution accuracy, and prompts were 8–11% shorter.

Retrieval found every required table on these small schemas, so missing tables did not cause the errors. With all Spider
databases pooled (1,053 tables), it found every required table for 88.7% of questions, up from 84.3% with the Milestone 3
settings, but SQL accuracy was not measured there. Comparing the final system with the full-schema baseline on a large
database is the most useful next experiment.

## 7. Reproducing

```bash
make setup db enterprise gold test     # databases, gold validation, unit tests
make spider-data                       # Spider 1.0 + official test-suite databases (~7 GB, outside the repo)
make final-check final-retrieval       # no API key: self-tests and retrieval experiments
make final-spider                      # main LLM runs (resumable: responses are cached on disk)
make final-p1                          # optional: synthetic-database runs (only 5 of these were completed)
make final-report                      # tables -> results/final/summary.md and this document
```
