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

    # Write endpoints (simulated upstream changes, scan now, approve/hold from the radar,
    # reset) have no login yet, so they are off unless explicitly enabled. scripts/dev.py
    # turns them on locally. Real logins replace this in a later milestone.
    demo_writes: bool = False

    site_url: str = "http://localhost:5173"  # linked from Slack messages
    slack_webhook_url: str = ""  # incoming webhook; empty = don't post to Slack
    slack_signing_secret: str = ""  # verifies Approve/Hold button clicks from Slack


settings = Settings()
