"""The scheduled watcher.

In AWS, EventBridge Scheduler invokes `scheduled_scan` every 15 minutes (infra comes with
the backend deploy). Locally: `uv run python -m app.jobs`. While the radar page is open it
also calls POST /api/watcher/scan every few seconds, which runs this same function, so the
demo doesn't have to wait 15 minutes; with nobody watching, the database can sleep.
"""

import logging

from sqlalchemy import Engine, func, select

from app import alerting, events, queries, slack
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
    return ScanOut(scanned_at=scanned_at, alerts=created, sources=catalog)


def scheduled_scan(event=None, context=None) -> dict:
    """AWS Lambda entry point for the schedule."""
    result = run_scan(get_engine())
    summary = {"alerts": len(result.alerts), "levels": [a.level for a in result.alerts]}
    log.info("Scan done: %s", summary)
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(scheduled_scan())
