"""Run the API locally with a real Postgres, no install needed.

    cd backend && uv run python scripts/dev.py

Starts Postgres from the pgserver package with its data in backend/.pgdata (kept between
runs), applies migrations, seeds the demo data if the tables are empty, then serves the
API on http://127.0.0.1:8000. With DATABASE_URL already set (e.g. a Neon branch), it uses
that database instead of starting one.
"""

import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


def main() -> None:
    # Locally the demo's write endpoints (upstream changes, scan now, approve/hold, reset)
    # are on. They stay off anywhere DEMO_WRITES isn't set.
    os.environ.setdefault("DEMO_WRITES", "true")
    if not os.environ.get("DATABASE_URL"):
        import pgserver

        server = pgserver.get_server(BACKEND / ".pgdata", cleanup_mode="stop")
        os.environ["DATABASE_URL"] = server.get_uri()
        print("Postgres (pgserver) running with data in backend/.pgdata")

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    command.upgrade(cfg, "head")

    from app.db import get_engine
    from app.seed import SeedRefused, load_seed, seed

    try:
        with get_engine().begin() as conn:
            counts = seed(conn, load_seed())
        print("Seeded demo data:", counts)
    except SeedRefused:
        print("Demo data already loaded (python -m app.seed --reset to reload).")

    from app.accounts import ensure_accounts

    with get_engine().begin() as conn:
        if added := ensure_accounts(conn):
            print(f"Added {added} sign-in accounts (passwords: demo-accounts.local.md)")

    # The effort model: databases from before milestone 5 get the ticket history, and the
    # first start trains a model (a few seconds) so evaluations can use it.
    from sqlalchemy import func, select

    from app.effort import active_model
    from app.seed import seed_ticket_history
    from app.tables import past_tickets

    with get_engine().begin() as conn:
        reloaded = not conn.execute(select(func.count()).select_from(past_tickets)).scalar_one()
        if reloaded:  # empty after a migration that changed the history's shape
            print("Loaded", seed_ticket_history(conn), "finished tickets for the effort model")
        has_model = active_model(conn) is not None
    if reloaded or not has_model:
        from app.train import train

        result = train(get_engine())
        print("Trained effort model", result["version"], "promoted" if result["promoted"] else "NOT promoted")

    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
