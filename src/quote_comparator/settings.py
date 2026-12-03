"""Configuration from environment variables (12-factor). See .env.example."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # LLM
    llm_provider: Literal["offline", "gemini"] = "offline"
    # SecretStr: repr/str/model_dump show '**********', so the key cannot leak through logs or test failures.
    google_api_key: SecretStr | None = None
    extract_model: str = "gemini-3.5-flash-lite"
    chat_model: str = "gemini-3.5-flash-lite"
    llm_cache_enabled: bool = True
    llm_cache_dir: Path | None = None  # default: DATA_DIR/llm_cache
    max_llm_calls_per_day: int = 200

    # Storage
    data_dir: Path = Path("data")
    database_url: str = ""

    # Feature flags (kill switches)
    pipeline_enabled: bool = True
    ai_recommendation_enabled: bool = True

    # Guardrails
    max_file_mb: int = 10
    max_pages: int = 40
    min_quotes: int = 2
    max_quotes: int = 6

    # Comparison
    scenario_losses: list[float] = [100_000, 1_000_000, 5_000_000]

    # Logging level of the API (DEBUG, INFO, WARNING, ERROR). `qc dev` uses WARNING unless LOG_LEVEL is set.
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Local run (`qc dev` / `qc serve`): preferred ports; `qc dev` moves to the next free port if one is busy.
    api_port: int = Field(default=8010, ge=1, le=65535)
    ui_port: int = Field(default=8501, ge=1, le=65535)
    # Where the UI finds the API. 127.0.0.1, not localhost: on Windows localhost can reach another program
    # (e.g. a WSL service on the same port). `qc dev` sets it for the UI it starts.
    api_url: str = "http://127.0.0.1:8010"

    @property
    def db_url(self) -> str:
        return self.database_url or f"sqlite:///{(self.data_dir / 'app.sqlite').as_posix()}"

    @property
    def cache_dir(self) -> Path:
        return self.llm_cache_dir or self.data_dir / "llm_cache"

    @property
    def checkpoint_path(self) -> Path:
        """SQLite checkpoint file; used only when DATABASE_URL is not PostgreSQL (then checkpoints go there)."""
        return self.data_dir / "checkpoints.sqlite"

    def ensure_dirs(self) -> None:
        for sub in ("", "files", "llm_cache"):
            (self.data_dir / sub).mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
