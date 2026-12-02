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
    llm_model: str = field(default_factory=lambda: os.getenv("SDA_MODEL", "claude-opus-5-5"))
    llm_effort: str = field(default_factory=lambda: os.getenv("SDA_EFFORT", "low"))
    embed_model: str = field(default_factory=lambda: os.getenv("SDA_EMBED_MODEL", "BAAI/bge-small-en-v1.5"))
    max_rows: int = int(os.getenv("SDA_MAX_ROWS", "1000"))
    statement_timeout_ms: int = int(os.getenv("SDA_STATEMENT_TIMEOUT_MS", "15000"))
    max_retries: int = int(os.getenv("SDA_MAX_RETRIES", "2"))
    cache_dir: Path = ROOT / ".cache"
    results_dir: Path = ROOT / "results"


settings = Settings()
