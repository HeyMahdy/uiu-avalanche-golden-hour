"""Settings, read from the environment or from .env in the repository root."""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True)

    city_url: str
    city_key: SecretStr = Field(min_length=1)
    database_url: SecretStr

    # Only needed to read bank documents and messages, not to receive events.
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-6-luna"  # reads everything
    openai_rules_model: str = "gpt-6.2-sol"  # reads the few documents that set freeze rules again

    # The one admin of the front end. Created at the start, and changed when these change.
    admin_email: str = ""
    admin_password: SecretStr = SecretStr("")

    # The admin can search this file. Empty: log to the console only.
    log_file: str = str(ENV_FILE.parent / "backend" / "logs" / "golden-hour.log")

    # Waits between retries when the city does not answer: doubles from base to max.
    retry_base_seconds: float = 0.5
    retry_max_seconds: float = 5.0

    @field_validator("city_url")
    @classmethod
    def _no_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @property
    def async_database_url(self) -> str:
        """Hosting providers give postgres:// or postgresql://; SQLAlchemy needs the driver, and that says ssl=."""
        scheme, separator, rest = self.database_url.get_secret_value().partition("://")
        if scheme in ("postgres", "postgresql"):
            scheme = "postgresql+asyncpg"
            rest = re.sub(r"([?&])sslmode=", r"\1ssl=", rest)
        return f"{scheme}{separator}{rest}"

    def secrets(self) -> list[str]:
        """What must never appear in a log."""
        found = [item.get_secret_value() for item in (self.city_key, self.openai_api_key, self.admin_password)]
        return [*found, unquote(urlsplit(self.database_url.get_secret_value()).password or "")]
