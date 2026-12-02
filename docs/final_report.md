# Smart Database Assistant — Final Report

Team: Gurleen Kaur, Ananya Agarwal, Harindham Sharma

> **Status of this draft.** Everything below the result headings marked *auto* is generated from saved runs by
> `make final-report` (`eval/final_report.py`) and must not be edited by hand. Paragraphs marked **TODO** are to be
> written once the LLM runs are complete; they must describe what the tables show, including results that do not
> favour our system.

## 1. Summary and response to Milestone 3 feedback

The feedback asked for three things: an evaluation set that was not used to develop the method, a more realistic
large-database setting than "15 real tables + 220 distractor tables", and the planned Spider comparison with a more
rigorous accuracy assessment. What changed:

| Feedback | What we did |
|---|---|
| Same questions used for tuning and reporting | The 63 Milestone 3 questions are now the **dev set** (they tuned the glossary, k, value lists and prompt). We wrote **81 new held-out test questions** for the 15-table database (incl. 10 follow-up pairs) and **40 enterprise questions**. Every system configuration was **frozen before any LLM run on held-out data** (`eval/configs.py`); the retrieval configuration was chosen on dev only by a rule fixed in advance (`eval/retrieval_select.py`). We report dev and test side by side, so the tuning gap is visible. |
| 220 distractors ≠ a real 235-table database | The distractors were schema text without rows, mostly template-generated, and deliberately did not overlap with the questions' concepts. We built a **real 235-table enterprise database** (`data/enterprise.py`): every table is physically created, populated and connected by 299 foreign keys. 11 **overlap tables** mimic the core concepts with a different definition or freshness (gross-sales roll-ups that include cancelled orders, a stale catalogue snapshot, a quarterly CRM extract, a second address table, invoices). The enterprise questions include *traps* (an overlap table looks right but is wrong), *overlap* questions (the overlap table is the right source) and questions on the 220 department tables. As an independent check with schemas we did not write, we also pool **all 206 Spider databases (1,053 real tables)** into one catalogue for retrieval. |
| Spider comparison | Spider 1.0 **dev** (stratified sample, official execution accuracy **and test-suite accuracy**) and Spider 1.0 **test** (held out, 40 unseen databases, official execution accuracy), scored with the vendored **official evaluator** (`eval/spider/official`), per official hardness level. |
| More rigorous accuracy assessment | Pinned reference date for relative-date questions; **strict** execution accuracy (exact column set) next to the relaxed score; **95% Wilson intervals**; **3 repeats** for run-to-run variance; **exact McNemar tests** for paired comparisons on the same questions; harness self-tests at 100%; automatic failure categories plus a two-annotator manual review with Cohen's κ, including a sample of answers scored *correct*. |

<!-- AUTO:setup -->
Main model: `gemini-3.5-flash-lite`. Reference date for relative dates: 2026-11-16. Configurations frozen in `eval/configs.py`.
<!-- /AUTO -->

## 2. System

Natural-language question → schema retrieval → SQL generation → static guardrails → read-only execution → answer
table, one-line summary and chart; up to two repair rounds; follow-up questions use the previous turn's question and SQL.

* **Retrieval** (`sda/retrieval.py`). Each table is a short document (name, comment, columns, join partners);
  dense (bge-small) and BM25 rankings are fused (RRF); the top-k tables are *anchors*. Added after Milestone 3:
  a **value index** (a stored value such as "Laptops" in the question links its table; values found in 3+ tables are
  ignored as uninformative) and **table-name matching** ("purchase orders" links `purchase_orders` but not `orders`).
  Business-glossary terms add implied tables ("revenue" → `order_items`, `orders`). **Join-path completion** adds the
  cheapest connecting tables in the FK graph (score-aware approximate Steiner tree).
* **Generation** (`sda/prompts.py`). Prompt v2 fixes the Milestone 3 failure causes found on the dev set: the
  cancelled-orders rule is scoped to money amounts, relative dates are spelled out as whole calendar periods with
  examples, ties and "share" definitions are explicit, and snapshot/summary tables are to be used only when asked for.
  In the chat UI the model may ask a **clarifying question** for genuinely ambiguous terms (off in benchmark runs).
* **Guardrails** (`sda/guardrails.py`): one read-only SELECT, no write/DDL/locking nodes, blocked functions and system
  catalogs, hallucinated table/column detection (feeds the repair loop). SQLite's double-quoted string literals are now
  handled (found when running Spider's gold SQL through the pipeline). Execution runs in a read-only transaction with a
  timeout; the deployed role (`data/deploy_supabase.py`) cannot write at all.
* **Recovery**: a refusal or unknown-table error under RAG widens the context once — but no longer for requests to
  change data, which only doubled the calls for destructive requests in Milestone 3.

## 3. Evaluation design

**Question sets** (`eval/gold/`, validated by `make gold`: every gold query runs, passes the guardrails and returns
a non-empty result; top-N questions were checked for ties at the cut-off).

| Set | Use | Questions | Composition |
|---|---|---|---|
| dev (`gold_ecommerce.py`) | development only | 63 | 15 easy, 18 medium, 18 hard, 12 adversarial |
| test (`gold_test.py`) | held out | 81 | 15 easy, 18 medium, 18 hard, 10 adversarial, 10 follow-up pairs |
| enterprise (`gold_enterprise.py`) | held out | 40 | 8 trap, 6 overlap, 21 department-table, 5 adversarial |
| Spider 1.0 dev | external, comparability | 200 (stratified) | official hardness mix, 20 databases |
| Spider 1.0 test | external, held out | 300 (stratified) | official hardness mix, 40 unseen databases |

**Configurations** (frozen, `eval/configs.py`): *Full schema* (baseline), *Final system* (RAG), *Plain top-4*
(ablation), and the *Milestone 3 system* and baseline as submitted, so the effect of the post-M3 changes is
measured on held-out data rather than on the questions that motivated them.

**Metrics.** Execution accuracy (EX): relaxed (gold columns must appear among the predicted columns, rows compared as a
multiset or as a list when order matters, numbers at 2 decimals) and **strict** (exactly the gold columns). Valid-SQL
rate, safe-refusal rate on adversarial items, and trajectory metrics (all gold tables in the first context, LLM calls,
tokens, latency, cost). Relative dates use a pinned reference date (`SDA_TODAY=2026-11-16`, the day after the data ends)
for gold and predicted SQL alike. Spider uses the official comparison (`eval_exec_match`) and, on dev, the official
test-suite databases.

**Statistics.** 95% Wilson intervals for accuracies (repeat 1); mean ± SD over 3 repeats; exact McNemar tests on
questions answered by both systems. With 51–71 answerable questions per set, differences under ~8–10 points are
usually not significant, and we say so where it applies.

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

### 4.1 Held-out test questions, 15-table database (*auto*)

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

**TODO** — interpretation (targets: EX ≥ 80% overall, ≥ 65% hard; valid SQL ≥ 95%; safe refusal ≥ 90%).

### 4.2 Development vs held-out (*auto*)

<!-- AUTO:dev_gap -->
(needs dev and test runs)
<!-- /AUTO -->

**TODO** — how much of the Milestone 3 dev accuracy carried over to unseen questions.

### 4.3 Real 235-table enterprise database (*auto*)

Same held-out test questions, now on the enterprise database (core data identical, 220 more populated tables):

<!-- AUTO:main_test235 -->
| Configuration | EX r1 [95% CI] | EX mean ± SD (R) | strict EX | EX easy | EX medium | EX hard | EX followup | valid SQL | safe refusal | all tables in context | prompt tokens | LLM calls/q | latency s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Final system (RAG) | 88.7% [79–94] | 88.7 ± 0.0 (1) | 70.4% | 93.3% (n=15) | 88.9% (n=18) | 77.8% (n=18) | 100.0% (n=10) | 100.0% | 100.0% | 90.1% | 2,746 | 1.10 | 26.8 |
<!-- /AUTO -->

<!-- AUTO:paired_test235 -->
(needs both runs)
<!-- /AUTO -->

Enterprise questions (trap / overlap / department tables):

<!-- AUTO:main_enterprise -->
(no runs yet)
<!-- /AUTO -->

<!-- AUTO:paired_enterprise -->
(needs both runs)
<!-- /AUTO -->

**TODO** — does the full-schema baseline degrade on the real database as it did with schema-only padding; how often
each system falls into the overlap traps (see failure categories).

### 4.4 Spider 1.0 (*auto*)

<!-- AUTO:spider -->
(no Spider runs yet)
<!-- /AUTO -->

**TODO** — comparison with published zero-shot LLM results on Spider (cite the exact metric: EX vs test-suite), and
whether RAG costs accuracy on Spider's small schemas.

### 4.5 Retrieval (no LLM) (*auto*)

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

Held-out retrieval (not used for any choice):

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

All 206 Spider databases pooled into one catalogue of 1,053 real tables (full schema ≈ 113k prompt tokens):

<!-- AUTO:pooled -->
| config | n | join_recall | top_anchor_right_db | avg_tables | avg_tokens | jr_easy | jr_medium | jr_hard | jr_extra |
|---|---|---|---|---|---|---|---|---|---|
| hybrid-k5-steiner_w-nocol | 300 | 0.843 | 0.773 | 5.2 | 565.5 | 0.908 | 0.925 | 0.769 | 0.660 |
| hybrid-k6-steiner_w-nocol-val-name | 300 | 0.887 | 0.773 | 6.9 | 774.5 | 0.938 | 0.950 | 0.815 | 0.760 |
<!-- /AUTO -->

### 4.6 Models (*auto*)

<!-- AUTO:models -->
(only one model evaluated so far)
<!-- /AUTO -->

### 4.7 Failure analysis (*auto* + manual)

<!-- AUTO:errors -->
(run `python -m eval.error_analysis`)
<!-- /AUTO -->

**TODO** — two annotators label `results/final/review/failures__*.csv` and `correct_sample__*.csv` independently;
report Cohen's κ (`python -m eval.error_analysis --agreement <csv>`) and the share of "correct" answers that were
right for the wrong reason.

### 4.8 User study

Protocol, tasks and questionnaire: `study/`. Results: `results/user_study/summary.md` (`python -m eval.user_study`).
**TODO** — 5–8 participants without SQL experience; targets ≥ 80% verified task success and ≥ 4.0/5 rating.

## 5. Limitations

* The enterprise database is generated by us; the pooled-Spider experiment adds real, independently written schemas
  but only for retrieval, because questions cannot span Spider databases.
* The test questions were written by the team after the method was frozen. They follow the same authoring rules as the
  dev set, so they are held out from *tuning* but not from the *authors' style*; Spider test addresses this.
* Relaxed EX accepts extra columns; strict EX and Spider's official metric do not. Both are reported.
* One main model family (Gemini) because of API access; the second model is reported where it was run.
* **TODO** anything the results reveal.

## 6. Reproducing

```bash
make setup db enterprise gold test     # databases, gold validation, unit tests
make spider-data                       # Spider 1.0 + official test-suite databases (~7 GB, outside the repo)
make final-check final-retrieval       # no API key: self-tests and retrieval experiments
make final-p1 final-spider final-p2    # LLM runs (resumable: responses are cached on disk)
make final-report                      # tables -> results/final/summary.md and this document
```
