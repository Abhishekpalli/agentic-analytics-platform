"""Runtime settings and the LLM factory.

The agent uses Anthropic's Claude when ANTHROPIC_API_KEY is set. Without a key
(or with AGENT_OFFLINE=1) it falls back to OfflineModel, a small rule-based
stand-in so the whole pipeline, tests and CI run with no API access.
Offline numbers are for smoke-testing only; report benchmark numbers from a
real model.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

try:  # optional: load .env if python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover
    pass


@dataclass(frozen=True)
class Settings:
    warehouse_path: Path = Path(os.getenv("WAREHOUSE_PATH", ROOT / "data" / "warehouse.duckdb"))
    manifest_path: Path = Path(os.getenv("DBT_MANIFEST", ROOT / "warehouse" / "target" / "manifest.json"))
    model: str = os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5")
    max_attempts: int = int(os.getenv("AGENT_MAX_ATTEMPTS", "3"))
    max_rows: int = int(os.getenv("AGENT_MAX_ROWS", "200"))
    query_timeout_s: float = float(os.getenv("AGENT_QUERY_TIMEOUT_S", "20"))
    # "full": columns + dbt docs + category values; "minimal": table/column names only (for A/B evals)
    schema_context: str = os.getenv("AGENT_SCHEMA_CONTEXT", "full")

    @property
    def offline(self) -> bool:
        return os.getenv("AGENT_OFFLINE") == "1" or not os.getenv("ANTHROPIC_API_KEY")


def get_llm(settings: Settings | None = None):
    settings = settings or Settings()
    if settings.offline:
        from agent.offline import OfflineModel

        return OfflineModel()
    from langchain_anthropic import ChatAnthropic

    # No temperature: current Claude models reject sampling parameters.
    return ChatAnthropic(model=settings.model, max_tokens=4096, timeout=120, max_retries=2)
