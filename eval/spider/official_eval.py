"""Thin wrapper around the vendored official Spider evaluation (eval/spider/official, Apache-2.0).

* hardness(db_path, sql)          -> 'easy' | 'medium' | 'hard' | 'extra'  (Spider's official levels)
* exec_match(db_path, pred, gold) -> official execution match on that database
* exec_match(..., suite_dir=...)  -> official *test-suite* match: the prediction must agree with the gold
                                     query on every distilled database of that db_id (Spider dev only)
* run_official(...)               -> runs official evaluation.py on gold/pred files and returns its report,
                                     used to cross-check our per-question aggregation
"""
from __future__ import annotations

import os
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from sda.config import settings

OFFICIAL = Path(__file__).parent / "official"


def _setup():
    import warnings
    warnings.filterwarnings("ignore", category=SyntaxWarning)  # regex escapes in the unmodified official code
    if str(OFFICIAL) not in sys.path:
        sys.path.insert(0, str(OFFICIAL))
    import nltk
    nltk_dir = settings.cache_dir / "nltk"
    if str(nltk_dir) not in nltk.data.path:
        nltk.data.path.insert(0, str(nltk_dir))
    try:
        nltk.data.find("tokenizers/punkt_tab")
    except LookupError:
        nltk.download("punkt_tab", download_dir=str(nltk_dir), quiet=True)


@lru_cache(maxsize=None)
def _schema(db_path: str):
    _setup()
    from process_sql import Schema, get_schema
    return Schema(get_schema(db_path))


def hardness(db_path: str, sql: str) -> str:
    _setup()
    from evaluation import Evaluator
    from process_sql import get_sql
    try:
        return Evaluator().eval_hardness(get_sql(_schema(db_path), sql))
    except Exception:
        return "unparsed"


def exec_match(db_path: str, pred: str, gold: str, suite_dir: str | None = None) -> bool:
    """Official execution match. With suite_dir, the db path points into the test-suite folder so
    every *.sqlite variant of that database is checked (test-suite accuracy)."""
    _setup()
    from exec_eval import eval_exec_match
    if not pred:
        return False
    if suite_dir:
        db_id = Path(db_path).parent.name
        db_path = str(Path(suite_dir) / db_id / f"{db_id}.sqlite")
    try:
        return bool(eval_exec_match(db_path, pred, gold, plug_value=False, keep_distinct=False,
                                    progress_bar_for_each_datapoint=False))
    except AssertionError:  # gold fails on a test-suite variant (rare); fall back to the original database
        return False


def run_official(gold_file: Path, pred_file: Path, db_dir: Path, table_file: Path, etype: str = "all") -> str:
    env = dict(os.environ, NLTK_DATA=str(settings.cache_dir / "nltk"))
    cmd = [sys.executable, "evaluation.py", "--gold", str(gold_file), "--pred", str(pred_file),
           "--db", str(db_dir), "--table", str(table_file), "--etype", etype]
    res = subprocess.run(cmd, cwd=OFFICIAL, capture_output=True, text=True, env=env, timeout=3600)
    return res.stdout + (("\n[stderr]\n" + res.stderr[-2000:]) if res.returncode else "")
