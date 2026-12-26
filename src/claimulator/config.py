"""Settings, read from environment variables (prefix `CLAIMULATOR_`) or `.env`."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CLAIMULATOR_", env_file=REPO_ROOT / ".env", extra="ignore"
    )

    # Everything the app writes lives under this one folder.
    home: Path = REPO_ROOT / "var"
    port: int = Field(default=8765, ge=1024, le=65535)
    llm: str = "qwen3.5-4b"
    context_tokens: int = Field(default=8192, ge=4096, le=32768)
    llm_start_timeout_s: float = 90.0
    llm_request_timeout_s: float = 180.0

    @property
    def models_dir(self) -> Path:
        return self.home / "models"

    @property
    def runtime_dir(self) -> Path:
        return self.home / "runtime"

    @property
    def data_dir(self) -> Path:
        return self.home / "data"

    @property
    def corpus_dir(self) -> Path:
        return self.home / "corpus"


@lru_cache
def get_settings() -> Settings:
    return Settings()
