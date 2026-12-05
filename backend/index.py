"""AWS Lambda entry point (handler: index.handler). One function does three jobs:

- API Gateway requests (everything under /api) go to FastAPI through Mangum;
- {"task": "scan"} is the watcher's schedule (EventBridge Scheduler, every 15 minutes);
- WebSocket events from API Gateway (/live) keep the list of open pages that changes are
  pushed to (app/live.py);
- {"task": "migrate"} is called by the release pipeline after uploading new code: it applies
  Alembic migrations, loads the fictional demo data into an empty database, and returns the
  version that is now live.

The file is called index.py because CloudFormation's placeholder code (before the first
release) must be an inline index.py, and both use the same handler setting.
"""

import logging
from typing import Any

from sqlalchemy import func, select

from app import live
from app.config import BACKEND_DIR, settings
from app.db import get_engine
from app.jobs import scheduled_scan
from app.main import handler as api_handler

log = logging.getLogger("radar")
logging.getLogger().setLevel(logging.INFO)


def migrate() -> dict[str, Any]:
    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from app.accounts import ensure_accounts
    from app.seed import SeedRefused, load_seed, seed, seed_ticket_history
    from app.tables import past_tickets

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.upgrade(cfg, "head")

    seeded, history = False, 0
    try:
        with get_engine().begin() as conn:
            seed(conn, load_seed())
            seeded = True
    except SeedRefused:
        pass  # data already there: keep it
    with get_engine().begin() as conn:
        if not conn.execute(select(func.count()).select_from(past_tickets)).scalar_one():
            history = seed_ticket_history(conn)
        accounts_added = ensure_accounts(conn)
    head = ScriptDirectory.from_config(cfg).get_current_head()
    result = {
        "version": settings.app_version,
        "commit": settings.app_commit,
        "migration": head,
        "seeded": seeded,
        "historyLoaded": history,
        "accountsAdded": accounts_added,
    }
    log.info("Migrated: %s", result)
    return result


def handler(event: Any, context: Any) -> Any:
    task = event.get("task") if isinstance(event, dict) else None
    if task is None and isinstance(event, dict) and event.get("requestContext", {}).get("eventType"):
        return live.handle(event, get_engine())  # WebSocket: CONNECT, DISCONNECT, MESSAGE
    if task is None:
        return api_handler(event, context)
    if task == "scan":
        return scheduled_scan(event, context)
    if task == "migrate":
        return migrate()
    raise ValueError(f"Unknown task: {task}")
