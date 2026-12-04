"""Who is signed in, which team they are on, and what that team may do.

The demo signs in by picking one of the fictional people in seed/people.json. In production the
company's SSO (Cognito, planned) says who you are and your team comes from your account's
groups; only `current_person` changes then, every rule below stays the same.

Everyone sees the same pages. The rules decide which buttons work, and the server checks them
again on every write, so a hidden or disabled button is never the only guard. The same rules
are in src/access.ts.
"""

import hashlib
import hmac
import json
from dataclasses import dataclass

from app.config import SEED_DIR, settings
from app.ticket_keys import TEAM_KEY

_DATA = json.loads((SEED_DIR / "people.json").read_text())
TEAMS: dict[str, dict] = {t["key"]: t for t in _DATA["teams"]}
PRODUCT = "PM"
COOKIE = "radar_person"


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    team: str
    role: str

    @property
    def team_name(self) -> str:
        return TEAMS[self.team]["name"]

    @property
    def label(self) -> str:
        """How the activity log names them, e.g. "Lena Park (Data Platform)"."""
        return f"{self.name} ({self.team_name})"


PEOPLE: dict[str, Person] = {p["id"]: Person(**p) for p in _DATA["people"]}


class Forbidden(Exception):
    """The signed-in person's team may not do this. The message says who may."""


# ── Sessions ────────────────────────────────────────────────────────────────────


def _secret() -> bytes:
    # SESSION_SECRET in production (SSM); otherwise derived from the database URL, which is
    # itself secret, so a deploy without the setting still can't be signed for from outside.
    base = settings.session_secret or f"radar-session:{settings.database_url}"
    return base.encode()


def sign(person_id: str) -> str:
    mac = hmac.new(_secret(), person_id.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{person_id}.{mac}"


def verify(cookie: str | None) -> Person | None:
    if not cookie or "." not in cookie:
        return None
    person_id, _ = cookie.rsplit(".", 1)
    if not hmac.compare_digest(sign(person_id), cookie):
        return None
    return PEOPLE.get(person_id)


# ── Teams of things ─────────────────────────────────────────────────────────────


def team_of_owner(owner: str) -> str | None:
    """A table's owner as the catalog writes it ("Data Platform team") → its team key."""
    name = owner.removesuffix(" team")
    return next((k for k, t in TEAMS.items() if t["name"] == name), None)


def team_of_ticket(ticket_id: str, area: str | None = None) -> str | None:
    prefix = ticket_id.split("-")[0]
    if prefix in TEAMS:
        return prefix
    return TEAM_KEY.get(area) if area else None


def _names(*keys: str) -> str:
    names = [TEAMS[k]["name"] for k in dict.fromkeys(keys) if k in TEAMS]
    if not names:
        return "nobody"
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


# ── Rules ───────────────────────────────────────────────────────────────────────


def require_product(person: Person, what: str) -> None:
    if person.team != PRODUCT:
        raise Forbidden(f"Only the Product team can {what}. You are on {person.team_name}.")


def require_owner(person: Person, owner: str, what: str) -> None:
    team = team_of_owner(owner)
    if person.team != team:
        raise Forbidden(f"Only the {owner} can {what}. You are on {person.team_name}.")


def affected_teams(direct: list[str], downstream: list[str]) -> set[str]:
    return {t for t in (team_of_ticket(i) for i in [*direct, *downstream]) if t}


def require_affected(person: Person, direct: list[str], downstream: list[str], what: str) -> None:
    """Approving a fix or proposing one: the teams whose tickets read the change or wait on them."""
    teams = affected_teams(direct, downstream)
    if person.team not in teams:
        raise Forbidden(f"Only {_names(*sorted(teams))} can {what}: their tickets are affected.")
