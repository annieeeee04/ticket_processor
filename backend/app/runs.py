"""Change runs: the agent turns an alert into steps, shows them first, then does them.

A run is planned from a playbook in seed/platforms.json, so planning calls no model and costs
no tokens. The affected team sees every step before anything happens, then lets the agent do
them all at once or one at a time (or skips some). Each step records its result; a step on an
internal platform records exactly what was filled into the platform's form, which the radar
shows as the evidence for that step.

What a step can do:
- radar: change the radar's own records (a ticket's reads, suggestion or acceptance);
- platform: file a request on an internal platform (fictional here: the request is recorded
  with an id and the filled form; a real integration would drive the platform's API or a
  browser and attach screenshots);
- notify: tell the table's owner in Slack (posted when a webhook is set, logged either way).

No code is changed by any step.
"""

import json
import logging
import re

from sqlalchemy import Connection, func, insert, select, update

from app import access, events, slack
from app.access import Person
from app.config import SEED_DIR, settings
from app.tables import alerts, change_runs, sources, ticket_reads, tickets

log = logging.getLogger(__name__)

_DATA = json.loads((SEED_DIR / "platforms.json").read_text())
PLATFORMS: dict[str, dict] = {p["id"]: p for p in _DATA["platforms"]}
PLAYBOOKS: dict[str, list[dict]] = _DATA["playbooks"]


class RunConflict(Exception):
    pass


def _fill(template: str, ctx: dict[str, str]) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: ctx.get(m[1], m[0]), template)


def _context(conn: Connection, alert) -> dict[str, str]:
    src = conn.execute(select(sources).where(sources.c.id == alert.source_id)).one()
    change = alert.change
    return {
        "source": src.name,
        "owner": src.owner_team,
        "column": change.get("column", ""),
        "newColumn": change.get("newColumn", ""),
        "from": change.get("from", src.name),
        "to": change.get("to", src.name),
        "direct": ", ".join(alert.direct),
        "fix": alert.fix,
    }


def plan(conn: Connection, alert) -> list[dict]:
    """The steps for this alert, from its change kind's playbook. Nothing is done yet."""
    ctx = _context(conn, alert)
    steps = []
    for i, spec in enumerate(PLAYBOOKS.get(alert.kind, []), start=1):
        step = {"n": i, "kind": spec["kind"], "title": _fill(spec["title"], ctx), "status": "pending"}
        if spec["kind"] == "radar":
            step["action"] = spec["action"]
            if "text" in spec:
                step["text"] = _fill(spec["text"], ctx)
        elif spec["kind"] == "platform":
            platform = PLATFORMS[spec["platform"]]
            step["platform"] = platform["id"]
            step["fields"] = [
                {"label": c["label"], "value": _fill(spec["fill"].get(c["id"], ""), ctx)}
                for c in platform["components"]
            ]
        steps.append(step)
    return steps


def _row(conn: Connection, run_id: int):
    row = conn.execute(select(change_runs).where(change_runs.c.id == run_id).with_for_update()).one_or_none()
    if row is None:
        raise LookupError(f"No run {run_id}")
    return row


def _alert(conn: Connection, alert_id: int):
    row = conn.execute(select(alerts).where(alerts.c.id == alert_id)).one_or_none()
    if row is None:
        raise LookupError(f"No alert {alert_id}")
    return row


def start(conn: Connection, alert_id: int, person: Person) -> dict:
    """Plan a run for an alert. Only the teams whose tickets are affected may."""
    alert = _alert(conn, alert_id)
    access.require_affected(person, list(alert.direct), list(alert.downstream), "let the agent apply a fix")
    if alert.status == "logged" or not alert.direct:
        raise RunConflict("Nothing reads this change, so there is nothing to apply.")
    open_run = conn.execute(
        select(change_runs.c.id).where(
            change_runs.c.alert_id == alert_id, change_runs.c.status.in_(["planned", "running"])
        )
    ).first()
    if open_run:
        raise RunConflict(f"Run {open_run.id} for this alert isn't finished yet.")
    steps = plan(conn, alert)
    if not steps:
        raise RunConflict(f"There is no playbook for a {alert.kind.replace('_', ' ')} yet.")
    row = conn.execute(
        insert(change_runs)
        .values(alert_id=alert_id, created_by=person.label, status="planned", steps=steps)
        .returning(*change_runs.c)
    ).one()
    events.log(
        conn,
        "agent",
        "run.planned",
        f"Planned {len(steps)} steps to apply the fix for {', '.join(alert.direct)}. Nothing is done until "
        "someone approves them.",
        subject_type="alert",
        subject_id=alert_id,
        person=person.label,
    )
    return run_out(row)


def _execute(conn: Connection, alert, step: dict) -> dict:
    """Do one step. Returns its result: a sentence and, for a platform, the filed request."""
    direct = list(alert.direct)
    if step["kind"] == "radar":
        action = step["action"]
        if action == "swap_column":
            change = alert.change
            conn.execute(
                update(ticket_reads)
                .where(
                    ticket_reads.c.ticket_id.in_(direct),
                    ticket_reads.c.source_id == alert.source_id,
                    ticket_reads.c.column_name == change["column"],
                )
                .values(column_name=change["newColumn"])
            )
            return {"text": f"Switched {', '.join(direct)} from {change['column']} to {change['newColumn']}."}
        if action == "update_suggestion":
            conn.execute(
                update(tickets)
                .where(tickets.c.id.in_(direct))
                .values(suggestion=alert.fix, updated_at=func.now())
            )
            return {"text": f"Suggestion updated on {', '.join(direct)}."}
        if action == "add_acceptance":
            for t in direct:
                current = conn.execute(select(tickets.c.acceptance).where(tickets.c.id == t)).scalar_one()
                if step["text"] not in current:
                    conn.execute(
                        update(tickets)
                        .where(tickets.c.id == t)
                        .values(acceptance=f"{current} {step['text']}", updated_at=func.now())
                    )
            return {"text": f"Added to the acceptance of {', '.join(direct)}: {step['text']}"}
        raise ValueError(f"Unknown radar action {action}")
    if step["kind"] == "platform":
        platform = PLATFORMS[step["platform"]]
        filed = conn.execute(select(func.count()).select_from(change_runs)).scalar_one()
        request_id = f"{platform['requestPrefix']}-{4000 + filed * 10 + step['n']}"
        return {
            "text": f"Filed {request_id} on the {platform['name']} ({platform['submit']}).",
            "evidence": {
                "platform": platform["name"],
                "url": platform["url"],
                "how": platform["how"],
                "fields": step["fields"],
                "submit": platform["submit"],
                "requestId": request_id,
                "simulated": True,
            },
        }
    if step["kind"] == "notify":
        owner = conn.execute(select(sources.c.owner_team).where(sources.c.id == alert.source_id)).scalar_one()
        text = f"{step['title']}. ({alert.change['summary']})"
        if settings.slack_webhook_url:
            try:
                slack._post(settings.slack_webhook_url, {"text": text})
                return {"text": f"Posted to Slack for the {owner}."}
            except Exception as err:  # noqa: BLE001
                return {"text": f"Slack post failed ({err}); logged instead."}
        return {"text": f"Slack isn't connected here; logged for the {owner} instead."}
    raise ValueError(f"Unknown step kind {step['kind']}")


def advance(conn: Connection, run_id: int, person: Person, action: str, n: int | None = None) -> dict:
    """Do or skip the next pending step (`n` must be it), or do all remaining steps ("all")."""
    row = _row(conn, run_id)
    alert = _alert(conn, row.alert_id)
    access.require_affected(person, list(alert.direct), list(alert.downstream), "approve the agent's steps")
    if row.status in ("done", "stopped"):
        raise RunConflict(f"Run {run_id} is {row.status}.")
    steps = [dict(s) for s in row.steps]
    pending = [s for s in steps if s["status"] == "pending"]
    if not pending:
        raise RunConflict("No steps left.")
    if action in ("run", "skip") and n != pending[0]["n"]:
        raise RunConflict(f"Step {pending[0]['n']} comes next.")
    todo = pending if action == "all" else pending[:1]
    now = conn.execute(select(func.now())).scalar_one().isoformat()
    for step in todo:
        if action == "skip":
            step |= {"status": "skipped", "by": person.label, "at": now}
            what = f"Skipped step {step['n']}: {step['title']}"
        else:
            try:
                with conn.begin_nested():  # a failed step leaves no half-done change behind
                    result = _execute(conn, alert, step)
                step |= {"status": "done", "by": person.label, "at": now, "result": result}
                what = f"Step {step['n']} done: {result['text']}"
            except Exception as err:  # noqa: BLE001
                step |= {"status": "failed", "by": person.label, "at": now, "result": {"text": str(err)}}
                what = f"Step {step['n']} failed: {err}"
        events.log(
            conn, "agent", "run.step", what, subject_type="alert", subject_id=alert.id, person=person.label
        )
        if step["status"] == "failed":
            break
    left = [s for s in steps if s["status"] == "pending"]
    failed = any(s["status"] == "failed" for s in steps)
    status = "stopped" if failed else ("running" if left else "done")
    conn.execute(update(change_runs).where(change_runs.c.id == run_id).values(steps=steps, status=status))
    if status == "done":
        # The fix is applied: the alert is resolved, as if its fix had been approved.
        conn.execute(
            update(alerts)
            .where(alerts.c.id == alert.id, alerts.c.status.in_(["open", "held"]))
            .values(
                status="approved",
                resolved_at=func.now(),
                resolved_by=f"{person.label} (agent run)",
                resolved_via="radar",
            )
        )
        events.log(
            conn,
            "agent",
            "run.done",
            f"Finished the fix for {', '.join(alert.direct)}: "
            f"{sum(s['status'] == 'done' for s in steps)} done, {sum(s['status'] == 'skipped' for s in steps)} skipped. "
            "No code was changed.",
            subject_type="alert",
            subject_id=alert.id,
        )
    return run_out(_row(conn, run_id))


def stop(conn: Connection, run_id: int, person: Person) -> dict:
    row = _row(conn, run_id)
    alert = _alert(conn, row.alert_id)
    access.require_affected(person, list(alert.direct), list(alert.downstream), "stop the agent")
    if row.status in ("done", "stopped"):
        raise RunConflict(f"Run {run_id} is already {row.status}.")
    conn.execute(update(change_runs).where(change_runs.c.id == run_id).values(status="stopped"))
    events.log(
        conn,
        "you",
        "run.stopped",
        f"Stopped run {run_id}.",
        subject_type="alert",
        subject_id=alert.id,
        person=person.label,
    )
    return run_out(_row(conn, run_id))


def run_out(row) -> dict:
    return {
        "id": row.id,
        "alertId": row.alert_id,
        "status": row.status,
        "createdBy": row.created_by,
        "createdAt": row.created_at.isoformat(),
        "steps": list(row.steps),
    }


def runs_by_alert(conn: Connection) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for row in conn.execute(select(change_runs).order_by(change_runs.c.id)):
        out.setdefault(row.alert_id, []).append(run_out(row))
    return out
