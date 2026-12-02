"""Frozen system configurations for the final evaluation.

Frozen on 2026-12-01, before any LLM run on held-out data. The retrieval part of `final` was chosen on
the dev set only (rule in eval/retrieval_select.py; that script also printed held-out retrieval scores
before this file was written, but they were not used for the choice). The prompt changes (v2) come from
the Milestone 3 failure analysis on the dev set, except the snapshot/summary-table rule, which was added
while the enterprise trap tables were being planned. Do not edit these after the first held-out run:
a changed method must get a new name and be reported as post-hoc.

  full     baseline: complete schema in the prompt (v2 prompt, so it differs from `final` only in context)
  final    the submitted system: v2 prompt + hybrid k=6 retrieval, score-aware join-path completion,
           glossary, value index, table-name matching, context widening (not for destructive requests)
  topk     ablation: plain top-4 retrieval, nothing else (v2 prompt)
  m3       the Milestone 3 system, re-created in the current code (m3 prompt plus a date line, M3 retrieval, widening also after destructive refusals)
  full_m3  the Milestone 3 baseline (m3 prompt, complete schema)
"""
from __future__ import annotations

from sda.pipeline import PipelineConfig
from sda.retrieval import RetrievalConfig

M3_RETRIEVAL = RetrievalConfig("hybrid", 5, "steiner_w", column_docs=False, glossary=True)
FINAL_RETRIEVAL = RetrievalConfig("hybrid", 6, "steiner_w", column_docs=False, glossary=True,
                                  value_links=True, name_match=True)
TOPK_RETRIEVAL = RetrievalConfig("hybrid", 4, "none", column_docs=False, glossary=False)

CONFIGS: dict[str, PipelineConfig] = {
    "full": PipelineConfig(strategy="full", prompt_version="v2"),
    "final": PipelineConfig(strategy="rag", retrieval=FINAL_RETRIEVAL, prompt_version="v2"),
    "topk": PipelineConfig(strategy="rag", retrieval=TOPK_RETRIEVAL, prompt_version="v2",
                           recover_retrieval_miss=False),
    "m3": PipelineConfig(strategy="rag", retrieval=M3_RETRIEVAL, prompt_version="m3",
                         skip_widen_destructive=False),
    "full_m3": PipelineConfig(strategy="full", prompt_version="m3", skip_widen_destructive=False),
}
