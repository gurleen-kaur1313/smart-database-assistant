PY := .venv/bin/python
# keep Python's bytecode cache out of the source tree (it stalls on iCloud-synced folders)
export PYTHONPYCACHEPREFIX ?= $(HOME)/.cache/sda-pycache
MODEL2 ?=            # second model for the model comparison, e.g. MODEL2=<id from `python -m sda.llm`>
SPIDER_DEV ?= 200    # Spider dev questions (stratified by official hardness); 0 = all 1,034
SPIDER_TEST ?= 300   # Spider test questions (held out); 0 = all 2,147

.PHONY: setup db enterprise gold test spider-data app supabase \
        final-check final-retrieval final-p1 final-p2 final-spider final-models final-report final \
        retrieval guardrails oracle eval-baseline eval-rag eval-ablation eval-scale report

setup:            ## create venv and install dependencies
	python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && cp -n .env.example .env || true

db:               ## (re)create the 15-table schema and load synthetic data into DATABASE_URL
	$(PY) -m data.seed
enterprise:       ## build the real, populated 235-table enterprise database (sda_enterprise)
	$(PY) -m data.enterprise
gold:             ## execute all gold queries (dev, test, enterprise) and refresh the JSONL files
	$(PY) -m eval.validate_gold
test:
	$(PY) -m pytest -q tests
spider-data:      ## download Spider 1.0 + official test-suite databases into $SDA_SPIDER_DIR (~7 GB)
	bash scripts/get_spider.sh
supabase:         ## deploy to Supabase into a dedicated schema with a read-only role (see data/deploy_supabase.py)
	$(PY) -m data.deploy_supabase
app:
	.venv/bin/streamlit run app/streamlit_app.py

# =================================================================== FINAL EVALUATION
# Configurations are frozen in eval/configs.py. LLM responses are cached on disk, so any target can be
# re-run after an interruption (e.g. the Gemini free-tier daily quota) and only missing calls are made.
# Approximate LLM calls (questions x configs x repeats x ~1.2 calls/question) are given per target.

final-check:      ## no API key: gold validation, unit tests, harness self-tests (gold SQL as generator)
	$(PY) -m eval.validate_gold
	$(PY) -m pytest -q tests
	$(PY) -m eval.run_eval --set dev --generator oracle --config final
	$(PY) -m eval.run_eval --set test --generator oracle --config final
	$(PY) -m eval.run_eval --set test --db enterprise --generator oracle --config full
	$(PY) -m eval.run_eval --set enterprise --generator oracle --config final
	$(PY) -m eval.spider.run_spider --split dev --sample $(SPIDER_DEV) --config final --generator oracle
	$(PY) -m eval.spider.run_spider --split test --sample $(SPIDER_TEST) --config final --generator oracle

final-retrieval:  ## no API key: retrieval selection on dev + held-out retrieval + pooled-Spider (~1,000 tables)
	$(PY) -m eval.retrieval_select
	$(PY) -m eval.spider.pooled_retrieval --sample $(SPIDER_TEST)

final-p1:         ## repeat 1 of every main comparison (~1,450 calls)
	$(PY) -m eval.run_eval --set test --config final
	$(PY) -m eval.run_eval --set test --config full
	$(PY) -m eval.run_eval --set test --config topk
	$(PY) -m eval.run_eval --set test --config m3
	$(PY) -m eval.run_eval --set test --db enterprise --config final
	$(PY) -m eval.run_eval --set test --db enterprise --config full
	$(PY) -m eval.run_eval --set test --db enterprise --config m3
	$(PY) -m eval.run_eval --set enterprise --config final
	$(PY) -m eval.run_eval --set enterprise --config full
	$(PY) -m eval.run_eval --set enterprise --config m3
	$(PY) -m eval.run_eval --set dev --config final
	$(PY) -m eval.run_eval --set dev --config full
	$(PY) -m eval.run_eval --set dev --config m3
	$(PY) -m eval.run_eval --set test --config full_m3

final-spider:     ## Spider dev + test, full schema vs final RAG (~1,300 calls with the default sizes)
	$(PY) -m eval.spider.run_spider --split dev --sample $(SPIDER_DEV) --config full
	$(PY) -m eval.spider.run_spider --split dev --sample $(SPIDER_DEV) --config final
	$(PY) -m eval.spider.run_spider --split test --sample $(SPIDER_TEST) --config full
	$(PY) -m eval.spider.run_spider --split test --sample $(SPIDER_TEST) --config final

final-p2:         ## repeats 2 and 3 of the held-out comparisons, for run-to-run variance (~1,750 calls)
	for r in 2 3; do \
	  for c in final full topk m3; do $(PY) -m eval.run_eval --set test --config $$c --repeat $$r; done; \
	  for c in final full m3; do $(PY) -m eval.run_eval --set test --db enterprise --config $$c --repeat $$r; \
	                             $(PY) -m eval.run_eval --set enterprise --config $$c --repeat $$r; done; \
	done

final-models:     ## second model on the held-out sets (~400 calls); needs MODEL2=...
	@test -n "$(MODEL2)" || (echo "set MODEL2=<model id>"; exit 1)
	$(PY) -m eval.run_eval --set test --config final --model $(MODEL2)
	$(PY) -m eval.run_eval --set test --config full --model $(MODEL2)
	$(PY) -m eval.run_eval --set enterprise --config final --model $(MODEL2)
	$(PY) -m eval.run_eval --set enterprise --config full --model $(MODEL2)

final-report:     ## failure categories + review sheets + all tables -> results/final/summary.md, docs/final_report.md
	$(PY) -m eval.error_analysis
	$(PY) -m eval.final_report

final: final-check final-retrieval final-p1 final-spider final-p2 final-report

# =================================================================== Milestone 3 experiments (kept for reference)
retrieval:        ## Experiment R: retrieval grid over schema sizes 15..235 (schema-only padding)
	$(PY) -m eval.retrieval_eval
guardrails:       ## Experiment G: attack SQL
	$(PY) -m eval.guardrail_eval
oracle:           ## harness self-test on the dev set (gold SQL as generator, must be 100%)
	$(PY) -m eval.run_eval --set dev --generator oracle --strategy full --out results/runs
	$(PY) -m eval.run_eval --set dev --generator oracle --strategy rag --out results/runs
eval-baseline:
	$(PY) -m eval.run_eval --set dev --strategy full --prompt m3 --out results/runs
eval-rag:
	$(PY) -m eval.run_eval --set dev --strategy rag --prompt m3 --out results/runs
eval-ablation:
	$(PY) -m eval.run_eval --set dev --strategy rag --k 4 --expansion none --no-glossary --no-recovery --prompt m3 --out results/runs
eval-scale:
	$(PY) -m eval.run_eval --set dev --strategy full --size 235 --prompt m3 --out results/runs
	$(PY) -m eval.run_eval --set dev --strategy rag --size 235 --prompt m3 --out results/runs
report:           ## Milestone 3 summary (results/summary.md)
	$(PY) -m eval.report
