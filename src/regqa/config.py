from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_model: str = "llama3.2"
    llm_api_key: SecretStr | None = None
    raw_data_dir: Path = Path("data/raw")
    log_level: str = "INFO"
    db_pool_max: int = Field(default=8, ge=1, le=64)
    model_cache_dir: Path = Path("data/models")
    semantic_min_similarity: float = Field(default=0.5, ge=0, le=1)
    semantic_min_margin: float = Field(default=0.05, ge=0, le=1)
    retrieval_k: int = Field(default=20, ge=1, le=100)


@lru_cache
def get_settings() -> Settings:
    return Settings()
