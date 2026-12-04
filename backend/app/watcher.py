"""The watcher's logic: compare catalog snapshots, trace which tickets a change breaks.

A line-for-line port of src/watcher.ts. Both are tested against the same expected results
in seed/watcher-cases.json, so the server watcher and the browser's offline watcher agree.
Data uses the same camelCase dict shapes as the API and seed files.
"""

from typing import Any

Source = dict[str, Any]
Ticket = dict[str, Any]
Change = dict[str, Any]

STALE_AFTER_DAYS = 1


def apply_upstream(op: dict[str, Any], sources: list[Source]) -> list[Source]:
    """Apply one simulated upstream change (seed/upstream.json) to a catalog."""
    out = []
    for s in sources:
        if s["id"] != op["source"]:
            out.append(s)
            continue
        s = {**s, "columns": list(s["columns"])}
        match op["type"]:
            case "move":
                s["name"], s["system"] = op["name"], op["system"]
            case "rename_column":
                s["columns"] = [op["to"] if c == op["from"] else c for c in s["columns"]]
            case "drop_column":
                s["columns"] = [c for c in s["columns"] if c != op["column"]]
            case "add_column":
                s["columns"].append(op["column"])
            case "stop_updates":
                s["lastUpdatedDaysAgo"] = op["days"]
            case other:
                raise ValueError(f"Unknown upstream change type: {other}")
        out.append(s)
    return out


def diff_sources(prev: list[Source], nxt: list[Source]) -> list[Change]:
    before_by_id = {s["id"]: s for s in prev}
    changes: list[Change] = []
    for after in nxt:
        before = before_by_id.get(after["id"])
        if before is None:
            continue

        if before["name"] != after["name"] or before["system"] != after["system"]:
            changes.append(
                {
                    "sourceId": after["id"],
                    "kind": "moved",
                    "from": f"{before['system']} {before['name']}",
                    "to": f"{after['system']} {after['name']}",
                    "summary": f"{before['name']} moved to {after['system']} as {after['name']}; "
                    f"the {before['system']} copy stopped updating",
                }
            )

        removed = [c for c in before["columns"] if c not in after["columns"]]
        added = [c for c in after["columns"] if c not in before["columns"]]
        # One column out and one in at the same position reads as a rename.
        if (
            len(removed) == 1
            and len(added) == 1
            and before["columns"].index(removed[0]) == after["columns"].index(added[0])
        ):
            changes.append(
                {
                    "sourceId": after["id"],
                    "kind": "column_renamed",
                    "column": removed[0],
                    "newColumn": added[0],
                    "summary": f"{after['name']}.{removed[0]} was renamed to {added[0]}",
                }
            )
        else:
            for c in removed:
                changes.append(
                    {
                        "sourceId": after["id"],
                        "kind": "column_dropped",
                        "column": c,
                        "summary": f"{after['name']}.{c} was dropped",
                    }
                )
            for c in added:
                changes.append(
                    {
                        "sourceId": after["id"],
                        "kind": "column_added",
                        "column": c,
                        "summary": f"{after['name']}.{c} was added",
                    }
                )

        if before["lastUpdatedDaysAgo"] <= STALE_AFTER_DAYS < after["lastUpdatedDaysAgo"]:
            changes.append(
                {
                    "sourceId": after["id"],
                    "kind": "stale",
                    "summary": f"{after['name']} has not updated in {after['lastUpdatedDaysAgo']} days",
                }
            )
    return changes


def analyze_impact(change: Change, tickets: list[Ticket], source: Source) -> dict[str, Any]:
    """Tickets that read the changed table or column, then every ticket after them."""
    live = [t for t in tickets if t["status"] != "done"]
    whole_table = change["kind"] in ("moved", "stale")

    def reads_it(t: Ticket) -> bool:
        return any(
            u["source"] == change["sourceId"] and (whole_table or change.get("column") in u["columns"])
            for u in t["uses"]
        )

    direct = [t["id"] for t in live if reads_it(t)]

    downstream: list[str] = []
    seen = set(direct)
    queue = list(direct)
    while queue:
        tid = queue.pop(0)
        for t in live:
            if tid in t.get("after", []) and t["id"] not in seen:
                seen.add(t["id"])
                downstream.append(t["id"])
                queue.append(t["id"])

    if not direct or change["kind"] == "column_added":
        level = 1
    elif change["kind"] == "stale":
        level = 2
    else:
        level = 3

    fix = suggest_fix(change, source) if direct else nothing_reads(change, source)
    return {"direct": direct, "downstream": downstream, "level": level, "fix": fix}


def nothing_reads(change: Change, source: Source) -> str:
    """With no open ticket reading the change, the fix is only to note it, whatever the change was."""
    if change["kind"] == "column_added":
        return "No action needed. Logged for reference."
    what = f"{source['name']}.{change['column']}" if change.get("column") is not None else source["name"]
    return f"No open ticket reads {what}, so nothing needs to change. Logged for reference."


def suggest_fix(change: Change, source: Source) -> str:
    match change["kind"]:
        case "moved":
            return (
                f"Switch reads to {source['name']} in {source['system']}. Before switching, compare 30 days "
                "of row counts and totals between the old and new tables."
            )
        case "column_renamed":
            return (
                f"Replace {change['column']} with {change['newColumn']} in every query that reads "
                f"{source['name']}, then rerun the ticket's acceptance check."
            )
        case "column_dropped":
            return (
                f"Ask the {source['owner']} what replaces {change['column']}. Until then, these tickets "
                "cannot be built as written."
            )
        case "stale":
            return (
                f"Ask the {source['owner']} when {source['name']} will update again, and add a freshness "
                "check that fails the job when data is older than 1 day."
            )
        case _:
            return "No action needed. Logged for reference."
