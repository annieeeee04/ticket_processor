import json
import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
# The fictional data. In the repo it sits next to backend/; the Lambda package carries a copy.
SEED_DIR = BACKEND_DIR / "seed" if (BACKEND_DIR / "seed").is_dir() else REPO_ROOT / "seed"
# Written by the release build (scripts/build_lambda.py): which version this package is.
BUILD_FILE = BACKEND_DIR / "build.json"

# Secrets in AWS SSM Parameter Store, under SSM_PREFIX (e.g. /ticket-radar/DATABASE_URL).
SSM_SECRETS = (
    "DATABASE_URL",
    "ANTHROPIC_API_KEY",
    "SLACK_WEBHOOK_URL",
    "SLACK_SIGNING_SECRET",
    "SITE_URL",
    "SESSION_SECRET",
)


class Settings(BaseSettings):
    """Read from environment variables (or backend/.env locally). Never hard-code secrets."""

    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    database_url: str = ""  # e.g. postgresql://user:pass@host/db?sslmode=require (Neon)
    app_version: str = "dev"  # set by the deploy workflow
    app_commit: str = "local"

    # Write endpoints (simulated upstream changes, scan now, approve/hold from the radar,
    # reset) are off unless explicitly enabled. scripts/dev.py turns them on locally. With them
    # on, each write also checks the signed-in person's team (app/access.py).
    demo_writes: bool = False
    # API Gateway's WebSocket management endpoint (https://<id>.execute-api.<region>.amazonaws.com/live),
    # set by the stack when EnableLive is on. Empty = nothing is pushed (app/live.py).
    live_endpoint: str = ""
    # Sign-in sessions end after this long without activity, and in any case this many hours
    # after signing in (app/access.py).
    session_idle_minutes: int = 30
    session_hours: int = 12
    # Signs the demo sign-in cookie. Empty = derived from DATABASE_URL (see app/access.py).
    session_secret: str = ""

    site_url: str = "http://localhost:5173"  # linked from Slack messages
    slack_webhook_url: str = ""  # incoming webhook; empty = don't post to Slack
    slack_signing_secret: str = ""  # verifies Approve/Hold button clicks from Slack

    # Claude drafts tickets for ideas (milestone 4). Without a key the feature is off.
    anthropic_api_key: str = ""
    draft_model: str = "claude-opus-5-5"  # claude-haiku-5-5 is about 40x cheaper
    claude_monthly_budget_usd: float = 5.0  # calls stop once this month's spend reaches it


def _apply_build_info(s: Settings) -> None:
    if BUILD_FILE.is_file() and "APP_VERSION" not in os.environ:
        info = json.loads(BUILD_FILE.read_text())
        s.app_version, s.app_commit = info["version"], info["commit"]


def _load_ssm_secrets(s: Settings, prefix: str, client=None) -> None:
    """In Lambda: read the secrets from SSM once per cold start. Missing ones stay empty (off)."""
    if client is None:
        import boto3  # in the Lambda runtime; not needed locally

        client = boto3.client("ssm")
    names = [f"{prefix.rstrip('/')}/{n}" for n in SSM_SECRETS]
    found = client.get_parameters(Names=names, WithDecryption=True)["Parameters"]
    for p in found:
        setattr(s, p["Name"].rsplit("/", 1)[1].lower(), p["Value"])


settings = Settings()
_apply_build_info(settings)
if os.environ.get("SSM_PREFIX"):
    _load_ssm_secrets(settings, os.environ["SSM_PREFIX"])
