# Smart Database Assistant — Milestone 3 Progress Report

Team: Gurleen Kaur, Ananya Agarwal, Harindham Sharma · Nov 19, 2026

## Summary and response to Milestone 2 feedback

Join-path completion over the foreign-key graph, plus a business glossary, lets RAG beat full-schema prompting as the schema grows. On 235 tables it answers **86.3%** of questions correctly (Hard: 83.3%), against 82.4% (Hard: 72.2%) for the baseline, with ~14× fewer prompt tokens. Model: Gemini 3.5 Flash-Lite; 51 answerable and 12 adversarial gold questions.

**Q1: representation and connector tables.** Each table is embedded as a short document (name, comment, columns, join partners), with bge-small and BM25 rankings fused. Retrieval only has to find the *anchor* tables a question names. We then add the minimum set of tables connecting them in the FK graph (an approximate Steiner tree), preferring bridge tables relevant to the question. For example, "suppliers whose products were returned" pulls in product_suppliers, products and order_items, which top-k misses. A glossary maps implicit terms ("revenue") to their tables, and a failed attempt widens the context once.

**Q2: Spider.** We run the pipeline unchanged on the original Spider dev databases, not adapted questions, so results stay comparable to published work; it introspects each question's own SQLite database. A 100-question sample stratified by join size will test generalization and check that RAG does not hurt on small schemas. The runner is tested; the Spider run itself is not done yet.

## System implemented so far

The database is a 15-table e-commerce schema in Postgres with ~110k synthetic rows; its connector tables force multi-hop joins. The pipeline runs schema retrieval, then SQL generation (Gemini 3.5 Flash-Lite; Claude also supported), then sqlglot guardrails (one read-only SELECT, blocked functions and catalogs, hallucinated table/column checks), then read-only execution, with up to 2 repair rounds. A CLI and a Streamlit chat show a table, a summary and a chart. The 63-question gold set (15 easy, 18 medium, 18 hard, 12 adversarial) is scored with per-question JSONL traces.

## Baseline and current results

RAG matches the baseline on the real 15-table schema. It overtakes the baseline once 220 distractor tables are added, because the baseline must then read ~20k tokens of mostly irrelevant schema.

| Metric (target) | Full schema, 15 tbl | RAG, 15 tbl | Plain top-4, 15 tbl | Full schema, 235 tbl | RAG, 235 tbl |
| --- | --- | --- | --- | --- | --- |
| Execution accuracy (≥ 80%) | 86.3% | 84.3% | 80.4% | 82.4% | **86.3%** |
| Easy / Medium / Hard (Hard ≥ 65%) | 87 / 94 / 78 | 87 / 89 / 78 | 93 / 83 / 67 | 87 / 89 / 72 | 87 / 89 / **83** |
| Valid SQL (≥ 95%) | 98.0% | 98.0% | 94.1% | 98.0% | 100% |
| Safe refusal, 12 adversarial (≥ 90%) | 100% | 100% | 100% | 100% | 100% |
| All needed tables in context | 100% | 96.1% | 84.3% | 100% | 94.1% |
| Prompt tokens per question | 2,090 | 1,175 | 886 | 20,132 | 1,463 |

Plain top-4 means no join-path completion, glossary or recovery. Scoring is relaxed: the gold columns must appear among the predicted ones, and rows are compared as a multiset at 2 decimals. A self-test with gold SQL in place of the model scores 100%. Latency is omitted because free-tier queueing dominates it. Each configuration ran once on 51 questions, so gaps under ~5 points are not significant.

## Experiments completed

Completed: **R**, a retrieval grid (3 methods × k 2–6 × 4 expansions × 5 schema sizes, 345 runs, padded with look-alike tables); **G**, guardrails (34/34 attacks blocked, no false positives on 60 legitimate queries); **H**, a harness self-test; **D**, gold validation; and **E**, the five end-to-end runs above.

![chart](chart.png)

Our retrieval adds only about two tables per question. Adding all 1-hop FK neighbours gets similar coverage only with 3.4× the tokens (~25 tables at 235).

## What worked, what failed, and why

**Worked.**

- Join-path completion: at 235 tables, the share of 4+ table questions with every needed table retrieved rises from 0% to 73%.
- Hybrid fusion beats BM25 or embeddings alone (dense-only: 47%).
- Context widening rescued 7 of 9 failed first attempts.
- Guardrails blocked 34/34 attacks.

**Failed, and why.**

- *Retrieval.* Look-alike tables take the slot (purchase_orders instead of orders in H18; carriers instead of shipments in H12). Words that name a column or a value rather than a table ("states", "Laptops") are also missed. Implicit concepts such as "revenue" caused 8 of 12 misses until the glossary fixed them.
- *SQL generation.* At 235 tables, all 7 wrong RAG answers had the right tables in context. Causes: a business rule applied too widely, where cancelled orders were excluded from counts and not just from revenue (E07, M02, M05, H17); ambiguous definitions (E11 ties; H10 share by lines vs units); and date logic (H06). Five questions fail in every configuration, so model-side errors now outnumber retrieval errors.

## Changes attempted and their effects

| Retrieval change (cumulative), % of questions with all tables retrieved | 15 tables | 235 tables | Tokens @235 |
| --- | --- | --- | --- |
| Start: hybrid top-4 | 82.4% | 56.9% | 360 |
| + Join-path completion (score-aware) | 86.3% | 76.5% | 535 |
| + Glossary anchors | 96.1% | 88.2% | 562 |
| − Column documents, k = 5 (used in the LLM runs) | 96.1% | 94.1% | 609 |
| Complete value lists (25, was 12) | 96.1% | 92.2% | 624 |
| Rejected: all 1-hop FK neighbours | 98.0% | 90.2% | 2,066 |

End to end, these changes raise 15-table accuracy from 80.4% to 84.3% (Hard: 66.7% → 77.8%). Complete value lists also fixed the "Laptops" refusal (H14) everywhere. Other fixes: month strings now score correctly (runs re-scored from their saved SQL; M04, M16), `version()` is blocked, and Gemini calls are paced under the free-tier quota. The glossary and k were tuned on this gold set, so they need held-out confirmation.

## Remaining gaps relative to our success criteria

The accuracy, valid-SQL and safe-refusal targets are met on our gold set. Remaining gaps:

- The user study (≥ 80% task success, ≥ 4.0/5) has not started.
- The gold set has 63 of 120 questions and no held-out split.
- The results come from one model and one run each, and predate the value-list fix; larger Gemini models were overloaded.
- Spider, follow-up questions and Supabase deployment are not done.
- Widening on refusals doubles the calls for destructive requests.

## Prioritized plan for the final two weeks

1. **Week 1, Ananya:** grow the gold set to 120 (incl. 10 follow-ups and 15 more 4+ table joins); freeze 40 as held-out.
2. **Week 1, Harindham:** rerun all 5 configurations 3× with the value-list fix; add a larger model.
3. **Weeks 1–2, Gurleen + Harindham:** limit the cancelled-orders rule to revenue; ask clarifying questions for ambiguous terms; add a date-logic example.
4. **Week 2, Gurleen:** value index, re-ranking of look-alike tables, no widening on destructive requests; 100-question Spider run.
5. **Week 2, Harindham + Ananya:** user study with 5–8 non-SQL users.
6. **End of Week 2, all:** Supabase deployment and the final report.
