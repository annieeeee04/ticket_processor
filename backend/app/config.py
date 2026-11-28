from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    """Read from environment variables (or backend/.env locally). Never hard-code secrets."""

    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    database_url: str = ""  # e.g. postgresql://user:pass@host/db?sslmode=require (Neon)
    app_version: str = "dev"  # set by the deploy workflow
    app_commit: str = "local"


settings = Settings()
