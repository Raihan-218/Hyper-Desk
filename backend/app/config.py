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


@lru_cache
def get_settings() -> Settings:
    return Settings()
