from decimal import Decimal
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables, or from backend/.env when running without Docker."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    jwt_secret: str = Field(min_length=32)
    access_token_minutes: int = 480
    # The embedding model is downloaded here once.
    model_cache_dir: str = ".models"

    redis_url: str = "redis://localhost:6379/0"
    # The email provider sends this with every webhook, to prove that it is the provider.
    webhook_secret: str = Field(min_length=32)

    ollama_url: str = "http://localhost:11434"
    llm_model: str = "qwen3:4b-instruct"
    # A local model is free. Set these for a paid one, and each run records what it cost.
    llm_input_usd_per_million: Decimal = Decimal(0)
    llm_output_usd_per_million: Decimal = Decimal(0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
