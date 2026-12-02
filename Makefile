PY := .venv/bin/python

.PHONY: setup db gold test retrieval guardrails oracle eval-baseline eval-rag eval-ablation eval-scale eval-models spider app

setup:            ## create venv and install dependencies
	python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && cp -n .env.example .env || true

db:               ## (re)create schema and load synthetic data into DATABASE_URL
	$(PY) -m data.seed

gold:             ## execute all gold queries, refresh gold_ecommerce.jsonl
	$(PY) -m eval.validate_gold

test:
	$(PY) -m pytest -q tests

# ---- experiments that need no API key
retrieval:        ## Experiment R: retrieval grid over schema sizes 15..235
	$(PY) -m eval.retrieval_eval
guardrails:       ## Experiment G: attack SQL
	$(PY) -m eval.guardrail_eval
oracle:           ## harness self-test (gold SQL as generator, must be 100%)
	$(PY) -m eval.run_eval --generator oracle --strategy full
	$(PY) -m eval.run_eval --generator oracle --strategy rag

# ---- experiments that need ANTHROPIC_API_KEY
eval-baseline:    ## Experiment E1 baseline: full schema in the prompt
	$(PY) -m eval.run_eval --strategy full
eval-rag:         ## Experiment E1 RAG: hybrid top-5 + glossary + score-aware join-path completion
	$(PY) -m eval.run_eval --strategy rag
eval-ablation:    ## Experiment E2: plain top-k (no join completion, no glossary, no recovery)
	$(PY) -m eval.run_eval --strategy rag --k 4 --expansion none --no-glossary --no-recovery
eval-scale:       ## Experiment E3: baseline vs RAG with 235-table schema
	$(PY) -m eval.run_eval --strategy full --size 235
	$(PY) -m eval.run_eval --strategy rag --size 235
eval-models:      ## Experiment E4: cheaper model
	$(PY) -m eval.run_eval --strategy rag --model claude-haiku-5-5
	$(PY) -m eval.run_eval --strategy full --model claude-haiku-5-5
spider:           ## Spider dev sample on original Spider DBs (needs data/spider)
	$(PY) -m eval.spider.run_spider --strategy full
	$(PY) -m eval.spider.run_spider --strategy rag

report:           ## collect all summaries into results/summary.md
	$(PY) -m eval.report

app:
	.venv/bin/streamlit run app/streamlit_app.py
