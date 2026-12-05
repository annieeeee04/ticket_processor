"""The watcher's scan.

It runs when something changes: a change made through the API is scanned for in the same
request (main.py), and a real catalog's own change events would call the scan task the same
way. EventBridge Scheduler also runs `scheduled_scan` every hour as a safety net. Open pages
don't poll it: new alerts are pushed to them (app/live.py). Locally: `uv run python -m app.jobs`.
"""

import logging

from sqlalchemy import Engine, func, select

from app import alerting, events, live, queries, slack
from app.db import get_engine
from app.schemas import ScanOut

log = logging.getLogger(__name__)


def run_scan(engine: Engine) -> ScanOut:
    with engine.begin() as conn:
        alerting.keep_demo_tables_fresh(conn)
        created = alerting.scan(conn)
        scanned_at = conn.execute(select(func.now())).scalar_one()
        catalog = queries.fetch_sources(conn)
    # After commit: Slack only hears about alerts that were really stored.
    sent = slack.notify(created)
    if sent:
        with engine.begin() as conn:
            for a in created:
                if a.level == 3:
                    text = "Sent an approval request to the ticket owners."
                elif a.level == 2:
                    text = "Posted a heads-up to Slack."
                else:
                    continue
                events.log(
                    conn, "system", "slack.sent", text, via="slack", subject_type="alert", subject_id=a.id
                )
    if created:
        push(engine, "alerts", "log", "sources")
    return ScanOut(scanned_at=scanned_at, alerts=created, sources=catalog)


def push(engine: Engine, *what: str) -> None:
    """Tell open pages what changed. Never fails the request that caused it."""
    try:
        with engine.begin() as conn:
            live.broadcast(conn, what)
    except Exception as err:  # noqa: BLE001
        log.warning("Push failed: %s", err)


def scheduled_scan(event=None, context=None) -> dict:
    """AWS Lambda entry point for the schedule."""
    result = run_scan(get_engine())
    summary = {"alerts": len(result.alerts), "levels": [a.level for a in result.alerts]}
    log.info("Scan done: %s", summary)
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(scheduled_scan())
