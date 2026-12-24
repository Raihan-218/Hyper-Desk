from decimal import Decimal
from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables, or from backend/.env when running without Docker."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    # One JSON object per line instead of text. Turn it on where a log tool reads the logs.
    log_json: bool = False

    jwt_secret: str = Field(min_length=32)
    access_token_minutes: int = 480
    # The embedding model is downloaded here once.
    model_cache_dir: str = ".models"

    redis_url: str = "redis://localhost:6379/0"
    # The email provider sends this with every webhook, to prove that it is the provider.
    webhook_secret: str = Field(min_length=32)

    # The mailbox that receives and sends the emails. Without these, only the webhook works.
    gmail_address: str | None = None
    gmail_app_password: SecretStr | None = None
    # Set this only for a Gmail account without private emails. Otherwise the support address
    # needs a plus, such as you+support@gmail.com.
    gmail_only_for_support: bool = False

    ollama_url: str = "http://localhost:11434"
    llm_model: str = "qwen3:4b-instruct"
    # A local model is free. Set these for a paid one, and each run records what it cost.
    llm_input_usd_per_million: Decimal = Decimal(0)
    llm_output_usd_per_million: Decimal = Decimal(0)
    # What one company can use in 24 hours, about 750 emails. After that, new emails go to a person.
    # Without this, a flood of emails could cost any amount with a paid model.
    daily_tokens: int = 1_000_000

    # The address of the review screen, if it isn't the address of the API. Browsers only let that
    # page use the API.
    web_origin: str | None = None
    # The public demo: visitors get a company of their own, and no email is really sent.
    demo: bool = False

    @field_validator("database_url")
    @classmethod
    def use_psycopg(cls, url: str) -> str:
        """Hosting providers hand out postgresql://, but SQLAlchemy needs the driver's name too."""
        scheme, _, rest = url.partition("://")
        return f"postgresql+psycopg://{rest}" if scheme in ("postgres", "postgresql") else url


@lru_cache
def get_settings() -> Settings:
    return Settings()
