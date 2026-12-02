"""Central configuration, read from environment / .env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@dataclass
class Settings:
    # Supabase / Postgres connection string. For Supabase use the pooler URI of a
    # read-only role (see data/readonly_role.sql). sqlite:///path.db is also accepted (Spider).
    database_url: str = field(default_factory=lambda: os.getenv(
        "DATABASE_URL", "postgresql://localhost:5432/sda_ecommerce"))
    # Postgres schema holding the tables. "public" locally; a dedicated schema (e.g. "sda") on a shared
    # Supabase project so seeding never touches anything else (see data/deploy_supabase.py).
    db_schema: str = field(default_factory=lambda: os.getenv("SDA_DB_SCHEMA", "public"))
    llm_model: str = field(default_factory=lambda: os.getenv("SDA_MODEL", "claude-opus-5-5"))
    llm_effort: str = field(default_factory=lambda: os.getenv("SDA_EFFORT", "low"))
    embed_model: str = field(default_factory=lambda: os.getenv("SDA_EMBED_MODEL", "BAAI/bge-small-en-v1.5"))
    max_rows: int = int(os.getenv("SDA_MAX_ROWS", "1000"))
    statement_timeout_ms: int = int(os.getenv("SDA_STATEMENT_TIMEOUT_MS", "15000"))
    max_retries: int = int(os.getenv("SDA_MAX_RETRIES", "2"))
    # Reference "today" for relative dates. The synthetic data ends 2026-11-15; pinning the date makes
    # "last month" / "this year" mean the same thing in every run (gold and predicted SQL alike).
    # Set SDA_TODAY= (empty) to use the real clock.
    today: str = os.getenv("SDA_TODAY", "2026-11-16")
    # Disk cache of LLM responses (.cache/llm_cache.sqlite): makes long runs resumable after a quota
    # cutoff and re-scoring free. Repeats of an experiment use different cache keys (see sda.llm).
    llm_cache: bool = os.getenv("SDA_LLM_CACHE", "1") == "1"
    # Large local data lives outside the repo when SDA_DATA_DIR / SDA_CACHE_DIR are set (e.g. to keep
    # ~7 GB of Spider databases out of an iCloud-synced folder).
    cache_dir: Path = Path(os.path.expanduser(os.getenv("SDA_CACHE_DIR", str(ROOT / ".cache"))))
    spider_dir: Path = Path(os.path.expanduser(os.getenv("SDA_SPIDER_DIR", str(ROOT / "data" / "spider"))))
    results_dir: Path = ROOT / "results"


settings = Settings()
