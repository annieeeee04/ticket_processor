"""Scanning the catalog, storing alerts, resolving them, and the demo's upstream changes."""

import json
from datetime import timedelta

from sqlalchemy import Connection, func, insert, select, text, update

from app import events, queries
from app.config import REPO_ROOT
from app.schemas import AlertOut, UpstreamActionOut
from app.tables import alerts, catalog_snapshots, sim_actions, source_columns, sources, tickets
from app.watcher import analyze_impact, diff_sources

UPSTREAM_ACTIONS = {a["id"]: a for a in json.loads((REPO_ROOT / "seed" / "upstream.json").read_text())}

# Two scans at once (the schedule and a browser tab) must not both diff the same snapshot.
SCAN_LOCK_KEY = 4815162342


class AlertConflict(Exception):
    pass


class UnknownAction(Exception):
    pass


def current_catalog(conn: Connection) -> list[dict]:
    return [s.model_dump(by_alias=True, exclude_none=True) for s in queries.fetch_sources(conn)]


def take_snapshot(conn: Connection) -> None:
    conn.execute(insert(catalog_snapshots).values(catalog=current_catalog(conn)))


def _alert_out(row) -> AlertOut:
    return AlertOut(
        id=row.id,
        change=row.change,
        level=row.level,
        direct=list(row.direct),
        downstream=list(row.downstream),
        fix=row.fix,
        status=row.status,
        detected_at=row.detected_at,
        latency_sec=row.latency_sec,
        resolved_by=row.resolved_by,
        resolved_via=row.resolved_via,
    )


def list_alerts(conn: Connection) -> list[AlertOut]:
    return [_alert_out(r) for r in conn.execute(select(alerts).order_by(alerts.c.id.desc()))]


def scan(conn: Connection) -> list[AlertOut]:
    """Compare the live catalog with the last snapshot; store an alert per change found.

    Nothing tells the watcher what changed: it only sees the before and after catalogs.
    Run inside a transaction; returns the alerts it created.
    """
    conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": SCAN_LOCK_KEY})
    now_catalog = current_catalog(conn)
    last = conn.execute(
        select(catalog_snapshots.c.catalog).order_by(catalog_snapshots.c.id.desc()).limit(1)
    ).scalar_one_or_none()
    if last is None:
        take_snapshot(conn)  # first scan ever: this is the baseline
        return []
    changes = diff_sources(last, now_catalog)
    if not changes:
        return []
    take_snapshot(conn)

    ticket_dicts = [t.model_dump(by_alias=True, exclude_none=True) for t in queries.fetch_tickets(conn)]
    by_id = {s["id"]: s for s in now_catalog}
    changed_at = dict(conn.execute(select(sources.c.id, sources.c.changed_at)).all())
    now = conn.execute(select(func.now())).scalar_one()

    created = []
    for change in changes:
        impact = analyze_impact(change, ticket_dicts, by_id[change["sourceId"]])
        when = changed_at.get(change["sourceId"])
        row = conn.execute(
            insert(alerts)
            .values(
                source_id=change["sourceId"],
                kind=change["kind"],
                change=change,
                level=impact["level"],
                status="logged" if impact["level"] == 1 else "open",
                direct=impact["direct"],
                downstream=impact["downstream"],
                fix=impact["fix"],
                latency_sec=max(0, round((now - when).total_seconds())) if when else None,
            )
            .returning(*alerts.c)
        ).one()
        created.append(_alert_out(row))
        _log_detection(conn, row.id, change, impact)
    return created


def _log_detection(conn: Connection, alert_id: int, change: dict, impact: dict) -> None:
    ref = {"subject_type": "alert", "subject_id": alert_id}
    events.log(
        conn, "system", "alert.detected", f"Scan found a change nobody announced: {change['summary']}.", **ref
    )
    if impact["level"] == 1:
        text_ = "Level 1: logged only." if impact["direct"] else "Level 1: no ticket reads it. Logged only."
    else:
        after = f"; {', '.join(impact['downstream'])} come after them" if impact["downstream"] else ""
        text_ = f"Level {impact['level']}: {', '.join(impact['direct'])} read it directly{after}."
    events.log(conn, "agent", "alert.traced", text_, **ref)


def resolve(conn: Connection, alert_id: int, action: str, via: str, by: str) -> AlertOut:
    """Approve or hold an alert. Approving writes the fix into the affected tickets' suggestion."""
    row = conn.execute(select(alerts).where(alerts.c.id == alert_id).with_for_update()).one_or_none()
    if row is None:
        raise LookupError(f"No alert {alert_id}")
    if row.status in ("approved", "logged"):
        raise AlertConflict(f"Alert {alert_id} is {row.status}; nothing to {action}.")
    if action == "hold" and row.status == "held":
        raise AlertConflict(f"Alert {alert_id} is already on hold.")

    new_status = "approved" if action == "approve" else "held"
    conn.execute(
        update(alerts)
        .where(alerts.c.id == alert_id)
        .values(status=new_status, resolved_at=func.now(), resolved_by=by, resolved_via=via)
    )
    if action == "approve" and row.direct:
        conn.execute(
            update(tickets)
            .where(tickets.c.id.in_(list(row.direct)))
            .values(suggestion=row.fix, updated_at=func.now())
        )
    ref = {"subject_type": "alert", "subject_id": alert_id}
    summary = row.change["summary"]
    if action == "hold":
        events.log(
            conn,
            "you",
            "alert.held",
            f"Held: {summary}. Stays open; reminder in 24 hours. Nothing is approved by default.",
            via=via,
            **ref,
        )
    else:
        events.log(
            conn, "you", "alert.approved", f"Approved the fix for {', '.join(row.direct)}.", via=via, **ref
        )
        events.log(
            conn,
            "agent",
            "suggestions.updated",
            f"Updated the suggestions on {', '.join(row.direct)}. No code was changed.",
            **ref,
        )
    return _alert_out(conn.execute(select(alerts).where(alerts.c.id == alert_id)).one())


# ── Demo: the simulated upstream team ───────────────────────────────────────────


def keep_demo_tables_fresh(conn: Connection) -> None:
    """Demo only: play the upstream jobs that refresh each table daily.

    The fictional catalog has no real jobs writing to it, so without this every table would
    look stale a day after seeding. Tables the simulated team deliberately stopped
    (stop_updates) are left alone, so that change is still detected. A real catalog
    reports true update times and never calls this.
    """
    stopped = [
        a["op"]["source"]
        for a in UPSTREAM_ACTIONS.values()
        if a["op"]["type"] == "stop_updates"
        and conn.execute(select(sim_actions).where(sim_actions.c.action_id == a["id"])).first()
    ]
    stmt = update(sources).values(last_updated_at=func.now())
    if stopped:
        stmt = stmt.where(sources.c.id.not_in(stopped))
    conn.execute(stmt)


def list_upstream_actions(conn: Connection) -> list[UpstreamActionOut]:
    applied = {r.action_id: r for r in conn.execute(select(sim_actions))}
    out = []
    for a in UPSTREAM_ACTIONS.values():
        done = applied.get(a["id"])
        alert_id = None
        if done is not None:
            alert_id = conn.execute(
                select(func.min(alerts.c.id)).where(
                    alerts.c.source_id == done.source_id, alerts.c.detected_at >= done.applied_at
                )
            ).scalar_one()
        out.append(
            UpstreamActionOut(
                id=a["id"],
                team=a["team"],
                label=a["label"],
                description=a["description"],
                applied_at=done.applied_at if done else None,
                alert_id=alert_id,
            )
        )
    return out


def apply_upstream_action(conn: Connection, action_id: str) -> None:
    """Change the catalog the way another team would. Tells the watcher nothing."""
    action = UPSTREAM_ACTIONS.get(action_id)
    if action is None:
        raise UnknownAction(action_id)
    if conn.execute(select(sim_actions).where(sim_actions.c.action_id == action_id)).first():
        raise AlertConflict(f"{action_id} was already made. Reset the demo to try it again.")

    op, sid = action["op"], action["op"]["source"]
    cols = source_columns.c
    match op["type"]:
        case "move":
            conn.execute(
                update(sources).where(sources.c.id == sid).values(name=op["name"], system=op["system"])
            )
        case "rename_column":
            conn.execute(
                update(source_columns)
                .where(cols.source_id == sid, cols.name == op["from"])
                .values(name=op["to"])
            )
        case "drop_column":
            conn.execute(source_columns.delete().where(cols.source_id == sid, cols.name == op["column"]))
        case "add_column":
            last = conn.execute(select(func.max(cols.position)).where(cols.source_id == sid)).scalar_one()
            conn.execute(
                insert(source_columns).values(source_id=sid, name=op["column"], position=(last or 0) + 1)
            )
        case "stop_updates":
            conn.execute(
                update(sources)
                .where(sources.c.id == sid)
                .values(last_updated_at=func.now() - timedelta(days=op["days"]))
            )
    conn.execute(update(sources).where(sources.c.id == sid).values(changed_at=func.now()))
    conn.execute(insert(sim_actions).values(action_id=action_id, source_id=sid))
    events.log(
        conn,
        "upstream",
        "upstream.changed",
        f"{action['team']}: {action['label']}. (Simulated: the teams that read it are not told.)",
        subject_type="source",
        subject_id=sid,
    )
