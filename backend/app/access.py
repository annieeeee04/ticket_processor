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
import time
from dataclasses import dataclass, replace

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
    via_admin: bool = False  # the admin is acting as this person

    @property
    def team_name(self) -> str:
        return TEAMS[self.team]["name"]

    @property
    def label(self) -> str:
        """How the activity log names them, e.g. "Lena Park (Data Platform)"."""
        return f"{self.name} ({self.team_name})" + (" · by admin" if self.via_admin else "")


PEOPLE: dict[str, Person] = {p["id"]: Person(**p) for p in _DATA["people"]}


class Forbidden(Exception):
    """The signed-in person's team may not do this. The message says who may."""


# ── Sessions ────────────────────────────────────────────────────────────────────


def _secret() -> bytes:
    # SESSION_SECRET in production (SSM); otherwise derived from the database URL, which is
    # itself secret, so a deploy without the setting still can't be signed for from outside.
    base = settings.session_secret or f"radar-session:{settings.database_url}"
    return base.encode()


# A session ends after this many idle minutes (the page sends a keepalive while you use it;
# background refreshes don't count), and in any case this many hours after signing in.
def idle_minutes() -> int:
    return settings.session_idle_minutes


def session_hours() -> int:
    return settings.session_hours


@dataclass(frozen=True)
class Session:
    """Who is signed in: an employee's own account, or the admin (optionally acting as someone)."""

    account_id: str
    is_admin: bool
    person: Person | None  # who actions are done as; None for the admin before picking someone


def _mac(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()[:32]


def sign(
    account_id: str,
    is_admin: bool = False,
    acting_id: str | None = None,
    now: float | None = None,
    issued: float | None = None,
) -> str:
    """The cookie: account|admin|acting-as|issued|last-active, then an HMAC of it."""
    active = int(now if now is not None else time.time())
    first = int(issued if issued is not None else active)
    payload = f"{account_id}|{int(is_admin)}|{acting_id or ''}|{first}|{active}"
    return f"{payload}.{_mac(payload)}"


def refreshed(cookie: str, now: float | None = None) -> str | None:
    """The same session with "last active" moved to now (a keepalive), or None if it has ended."""
    s = verify(cookie, now)
    if s is None:
        return None
    issued = int(cookie.rsplit(".", 1)[0].split("|")[3])
    acting = s.person.id if s.is_admin and s.person else None
    return sign(s.account_id, s.is_admin, acting, now, issued)


def verify(cookie: str | None, now: float | None = None) -> Session | None:
    if not cookie or "." not in cookie:
        return None
    payload, mac = cookie.rsplit(".", 1)
    if not hmac.compare_digest(_mac(payload), mac):
        return None
    t = now if now is not None else time.time()
    try:
        account_id, admin, acting_id, issued, active = payload.split("|")
        if t - int(active) > idle_minutes() * 60 or t - int(issued) > session_hours() * 3600:
            return None
    except ValueError:
        return None
    if admin == "1":
        acting = PEOPLE.get(acting_id) if acting_id else None
        return Session(account_id, True, replace(acting, via_admin=True) if acting else None)
    person = PEOPLE.get(account_id)
    return Session(account_id, False, person) if person else None


def search_people(q: str = "", team: str = "") -> list[Person]:
    """For the admin's picker: every word must match the name, role, team or username."""
    words = q.lower().split()
    found = []
    for p in PEOPLE.values():
        if team and p.team != team:
            continue
        hay = f"{p.name} {p.role} {p.team_name} {p.team} {p.id}".lower()
        if all(w in hay for w in words):
            found.append(p)
    return sorted(found, key=lambda p: (p.team_name, p.name))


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
