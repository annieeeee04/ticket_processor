"""A fictional history of finished tickets, with how long each one actually took.

The effort model (app/effort.py) learns from these. Real data would come from Jira; this
generator stands in for it, deterministically (same seed, same tickets), so training, tests
and the demo always see the same history.

How long a ticket takes depends on its area, priority, how many columns and tables it
reads, whether one of those is being migrated, how many tickets it waits on and how long
its title is, plus noise that is skewed to the right (some tickets run long). The model
is never told this formula; it has to find it in the data.
"""

import math
import random
from datetime import date, timedelta
from typing import Any

SEED = 20261201
PROJECTS = 200
FIRST_FINISH = date(2024, 9, 2)  # P-001 finished then; one project finishes every 4 days after it

BUILD_AREAS = ("Frontend", "Backend", "Database", "Data platform", "Data pipeline")
RELEASE_AREAS = ("STG", "QA", "Prod")
BASE_DAYS = {
    "Frontend": 4.0,
    "Backend": 5.0,
    "Database": 3.0,
    "Data platform": 6.0,
    "Data pipeline": 5.0,
    "STG": 1.5,
    "QA": 3.0,
    "Prod": 0.5,
}
PRIORITY_FACTOR = {"major": 1.35, "medium": 1.0, "low": 0.8}
TEAMS = {
    "Frontend": ("Web", "Growth"),
    "Backend": ("Platform", "Payments"),
    "Database": ("Platform",),
    "Data platform": ("Data", "Analytics"),
    "Data pipeline": ("Data", "Analytics"),
    "STG": ("Release",),
    "QA": ("QA",),
    "Prod": ("Release",),
}
TEAM_FACTOR = {
    "Web": 0.9,
    "Growth": 1.15,
    "Platform": 1.0,
    "Payments": 1.2,
    "Data": 1.0,
    "Analytics": 1.1,
    "Release": 1.0,
    "QA": 1.0,
}
VERBS = ("Add", "Build", "Expose", "Migrate", "Backfill", "Show", "Store", "Validate", "Sync", "Report")
NOUNS = (
    "usage alerts",
    "invoice export",
    "account settings",
    "revenue rollup",
    "feature flags",
    "audit trail",
    "billing events",
    "dashboard filters",
    "notification preferences",
    "data retention",
)
DETAILS = (
    "for enterprise accounts",
    "with retries",
    "behind a flag",
    "per workspace",
    "with an admin view",
    "from the nightly job",
    "into the warehouse",
    "for the EU region",
)


def _title(rng: random.Random, area: str) -> str:
    if area in RELEASE_AREAS:
        return {
            "STG": "Deploy to staging and run smoke tests",
            "QA": "Regression and acceptance testing",
            "Prod": "Release to production behind a flag",
        }[area]
    words = [rng.choice(VERBS), rng.choice(NOUNS)]
    words += rng.sample(DETAILS, rng.randint(0, 3))
    return " ".join(words)


def actual_days(rng: random.Random, t: dict[str, Any]) -> float:
    days = BASE_DAYS[t["area"]] * PRIORITY_FACTOR[t["priority"]] * TEAM_FACTOR[t["team"]]
    days *= 1 + 0.12 * t["columnsRead"] + 0.1 * max(t["sourcesRead"] - 1, 0)
    days *= 1 + 0.08 * t["after"]
    days *= 1.3 if t["readsMigrating"] else 1.0
    days *= 1 + 0.02 * max(len(t["title"].split()) - 6, 0)
    days *= math.exp(rng.gauss(0, 0.35))  # skewed to the right: some tickets run long
    return max(0.5, round(days * 2) / 2)


def generate(seed: int = SEED, projects: int = PROJECTS) -> list[dict[str, Any]]:
    """Finished tickets of `projects` past projects, oldest first."""
    rng = random.Random(seed)
    out: list[dict[str, Any]] = []
    for p in range(1, projects + 1):
        project = f"P-{p:03d}"
        finished_on = (FIRST_FINISH + timedelta(days=4 * (p - 1))).isoformat()
        areas = rng.sample(BUILD_AREAS, rng.randint(2, 5))
        build = [a for a in BUILD_AREAS if a in areas]  # workflow order: FE, BE, DB, DPLAT, DATA
        tickets = []
        for area in build:
            for _ in range(rng.choice((1, 1, 1, 2, 2, 3))):
                tickets.append({"area": area, "priority": rng.choice(("major", "medium", "medium", "low"))})
        tickets += [{"area": a, "priority": "medium"} for a in RELEASE_AREAS]
        n_build = len(tickets) - len(RELEASE_AREAS)
        for i, t in enumerate(tickets):
            t["id"] = f"{project}-{i + 1}"
            t["project"] = project
            t["finishedOn"] = finished_on
            t["team"] = rng.choice(TEAMS[t["area"]])
            t["title"] = _title(rng, t["area"])
            if t["area"] in RELEASE_AREAS:
                t["columnsRead"] = t["sourcesRead"] = 0
                t["readsMigrating"] = False
                # STG waits on every build ticket; QA on STG; Prod on QA.
                t["after"] = n_build if t["area"] == "STG" else 1
            else:
                t["sourcesRead"] = (
                    rng.choice((0, 1, 1, 2, 3)) if t["area"] != "Frontend" else rng.choice((0, 0, 1))
                )
                t["columnsRead"] = t["sourcesRead"] * rng.randint(1, 4)
                t["readsMigrating"] = t["sourcesRead"] > 0 and rng.random() < 0.15
                t["after"] = min(i, rng.choice((0, 1, 1, 2)))
            # Which tickets it waited on: the ones right before it (STG: every build ticket).
            t["afterIds"] = [f"{project}-{j + 1}" for j in range(i - t["after"], i)]
            t["actualDays"] = actual_days(rng, t)
            out.append(t)
    return out
