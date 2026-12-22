"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized configuration for CodePilot."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "CodePilot"
    app_env: Literal["development", "test", "production"] = "development"
    api_v1_prefix: str = "/api/v1"
    debug: bool = False

    # Database
    database_url: str = "sqlite:///./codepilot.db"
    db_echo: bool = False

    # Authentication & Security
    auth_enabled: bool = True
    jwt_secret: str = Field(default="dev-insecure-change-me-in-production")
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    api_keys_json: str = "{}"
    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = 120

    # LLM Provider
    llm_provider: Literal["mock", "gemini"] = "mock"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    llm_timeout_seconds: int = 60

    # Agent & Repair Budgets
    default_max_repair_attempts: int = 3
    default_max_tokens_budget: int = 120_000
    default_max_cost_usd: float = 2.0
    default_task_timeout_seconds: int = 600
    max_diff_lines: int = 1500
    max_diff_files: int = 25

    # Sandbox
    sandbox_backend: Literal["docker", "local_restricted"] = "docker"
    sandbox_image: str = "codepilot-sandbox:latest"
    sandbox_cpu_limit: float = 1.0
    sandbox_memory_limit: str = "512m"
    sandbox_pids_limit: int = 64
    sandbox_timeout_seconds: int = 120
    sandbox_max_output_bytes: int = 262_144
    sandbox_network_disabled: bool = True

    # Workspaces
    repos_base_dir: str = "./data/repos"
    worktrees_base_dir: str = "./data/worktrees"
    artifacts_base_dir: str = "./data/artifacts"

    # Logging
    log_level: str = "INFO"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
