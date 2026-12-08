"""Sign-in accounts: one per fictional employee, plus the admin.

Passwords are stored only as scrypt hashes (app/passwords.py). seed/accounts.json holds the
hashes the demo starts with; a database loads each account once, so a changed password
survives later releases and demo resets. Five wrong passwords lock an account for
15 minutes, which keeps guessing slow without any extra service.

    uv run python -m app.accounts --reload   # put every password back to seed/accounts.json
"""

import argparse
import json
import re
from datetime import timedelta

from sqlalchemy import Connection, func, insert, select, update

from app import events
from app.config import SEED_DIR
from app.passwords import check_password, hash_password
from app.tables import account_requests, accounts

MAX_ATTEMPTS = 5
LOCK_MINUTES = 15
MIN_LENGTH = 10
_DUMMY = hash_password("not-a-real-password")  # checked for unknown usernames, so timing gives nothing away


class SignInFailed(Exception):
    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


def seed_accounts() -> list[dict]:
    return json.loads((SEED_DIR / "accounts.json").read_text())["accounts"]


def ensure_accounts(conn: Connection) -> int:
    """Add the accounts this database doesn't have yet. Existing ones (and their passwords) stay."""
    have = set(conn.execute(select(accounts.c.id)).scalars())
    new = [a for a in seed_accounts() if a["id"] not in have]
    if new:
        conn.execute(
            insert(accounts),
            [
                {
                    "id": a["id"],
                    "username": a["username"],
                    "password_hash": a["passwordHash"],
                    "is_admin": a["admin"],
                }
                for a in new
            ],
        )
    return len(new)


def reload_passwords(conn: Connection) -> int:
    for a in seed_accounts():
        conn.execute(
            update(accounts)
            .where(accounts.c.id == a["id"])
            .values(
                username=a["username"],
                password_hash=a["passwordHash"],
                failed_attempts=0,
                locked_until=None,
                password_changed_at=None,
            )
        )
    return ensure_accounts(conn)


def sign_in(conn: Connection, username: str, password: str):
    """The account for these credentials, or SignInFailed. The same message whatever was wrong."""
    row = conn.execute(
        select(accounts).where(accounts.c.username == username.strip().lower()).with_for_update()
    ).one_or_none()
    if row is None:
        check_password(password, _DUMMY)
        raise SignInFailed("Wrong username or password.")
    now = conn.execute(select(func.now())).scalar_one()
    if row.locked_until and row.locked_until > now:
        minutes = max(1, round((row.locked_until - now).total_seconds() / 60))
        raise SignInFailed(
            f"Too many wrong passwords. Try again in {minutes} minute{'s' if minutes > 1 else ''}.", 429
        )
    if not check_password(password, row.password_hash):
        attempts = row.failed_attempts + 1
        values: dict = {"failed_attempts": attempts}
        if attempts >= MAX_ATTEMPTS:
            values = {"failed_attempts": 0, "locked_until": now + timedelta(minutes=LOCK_MINUTES)}
            events.log(
                conn,
                "system",
                "account.locked",
                f"Locked {row.username} for {LOCK_MINUTES} minutes after {MAX_ATTEMPTS} wrong passwords.",
            )
        conn.execute(update(accounts).where(accounts.c.id == row.id).values(**values))
        raise SignInFailed("Wrong username or password.")
    conn.execute(
        update(accounts)
        .where(accounts.c.id == row.id)
        .values(failed_attempts=0, locked_until=None, last_sign_in_at=now)
    )
    return row


# ── Changing your username or password ──────────────────────────────────────────
#
# You ask in Settings with your current password; the admin approves or rejects, and only an
# approved request changes anything. Changes are limited: a pending or approved request counts,
# a rejected or cancelled one doesn't, and you can have one pending request of each kind.
# The admin's own requests apply at once (there is nobody above the admin to approve them).

LIMITS: dict[str, tuple[int, timedelta, str]] = {
    "password": (3, timedelta(minutes=30), "30 minutes"),
    "username": (3, timedelta(days=30), "30 days"),
}
USERNAME = re.compile(r"^[a-z][a-z0-9._-]{2,31}$")
_COUNTS = ("pending", "approved")


class RequestRefused(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def _usage(conn: Connection, account_id: str, kind: str, now) -> dict:
    most, window, label = LIMITS[kind]
    times = sorted(
        conn.execute(
            select(account_requests.c.created_at).where(
                account_requests.c.account_id == account_id,
                account_requests.c.kind == kind,
                account_requests.c.status.in_(_COUNTS),
                account_requests.c.created_at > now - window,
            )
        ).scalars()
    )
    return {
        "kind": kind,
        "max": most,
        "window": label,
        "used": len(times),
        # When the oldest counted request leaves the window, one more is allowed.
        "next_at": times[0] + window if len(times) >= most else None,
    }


def _request_out(r, username: str | None = None) -> dict:
    return {
        "id": r.id,
        "account": username or r.account_id,
        "kind": r.kind,
        "new_username": r.new_username,
        "status": r.status,
        "created_at": r.created_at,
        "decided_at": r.decided_at,
        "decided_by": r.decided_by,
        "note": r.note,
    }


def _check_username(conn: Connection, account_id: str, name: str) -> str:
    name = name.strip().lower()
    if not USERNAME.match(name):
        raise RequestRefused(
            "Use 3 to 32 characters: lowercase letters, digits, dots, dashes or underscores, "
            "starting with a letter."
        )
    taken = conn.execute(
        select(accounts.c.id).where(accounts.c.username == name, accounts.c.id != account_id)
    ).first()
    if taken:
        raise RequestRefused("That username is taken.", 409)
    return name


def _apply(conn: Connection, r) -> None:
    if r.kind == "username":
        _check_username(conn, r.account_id, r.new_username)  # still free?
        conn.execute(update(accounts).where(accounts.c.id == r.account_id).values(username=r.new_username))
    else:
        conn.execute(
            update(accounts)
            .where(accounts.c.id == r.account_id)
            .values(password_hash=r.password_hash, password_changed_at=func.now())
        )


def request_change(
    conn: Connection,
    account_id: str,
    kind: str,
    current: str,
    *,
    new_username: str | None = None,
    new_password: str | None = None,
) -> dict:
    """File a request (the admin's own applies at once). Raises SignInFailed or RequestRefused."""
    row = conn.execute(select(accounts).where(accounts.c.id == account_id).with_for_update()).one()
    if not check_password(current, row.password_hash):
        raise SignInFailed("The current password is wrong.")
    values: dict = {"account_id": account_id, "kind": kind}
    if kind == "username":
        name = _check_username(conn, account_id, new_username or "")
        if name == row.username:
            raise RequestRefused("That is already your username.")
        values["new_username"] = name
    else:
        new = new_password or ""
        if len(new) < MIN_LENGTH:
            raise RequestRefused(f"Use at least {MIN_LENGTH} characters.")
        if new == current:
            raise RequestRefused("Pick a password different from the current one.")
        values["password_hash"] = hash_password(new)
    now = conn.execute(select(func.now())).scalar_one()
    if conn.execute(
        select(account_requests.c.id).where(
            account_requests.c.account_id == account_id,
            account_requests.c.kind == kind,
            account_requests.c.status == "pending",
        )
    ).first():
        raise RequestRefused(f"You already have a {kind} change waiting for the admin. Cancel it first.", 409)
    usage = _usage(conn, account_id, kind, now)
    if usage["used"] >= usage["max"]:
        wait = max(1, round((usage["next_at"] - now).total_seconds() / 60))
        when = f"{wait} minute{'s' if wait > 1 else ''}" if wait < 120 else f"{round(wait / 1440, 1):g} days"
        raise RequestRefused(
            f"You can change your {kind} {usage['max']} times in {usage['window']}. Try again in {when}.", 429
        )
    if row.is_admin:
        values |= {"status": "approved", "decided_at": now, "decided_by": "admin"}
    r = conn.execute(insert(account_requests).values(**values).returning(account_requests)).one()
    if row.is_admin:
        _apply(conn, r)
        events.log(conn, "system", f"account.{kind}", f"The admin changed their own {kind}.")
    else:
        what = f"to {r.new_username}" if kind == "username" else ""
        events.log(
            conn,
            "system",
            "account.request",
            f"{row.username} asked to change their {kind} {what}".strip() + ". Waiting for the admin.",
            subject_type="account_request",
            subject_id=r.id,
        )
    return _request_out(r, row.username)


def cancel_request(conn: Connection, account_id: str, request_id: int) -> None:
    done = conn.execute(
        update(account_requests)
        .where(
            account_requests.c.id == request_id,
            account_requests.c.account_id == account_id,
            account_requests.c.status == "pending",
        )
        .values(status="cancelled", decided_at=func.now(), decided_by=account_id)
    ).rowcount
    if not done:
        raise RequestRefused("No pending request of yours with that number.", 404)


def decide_request(conn: Connection, request_id: int, approve: bool, note: str | None = None) -> dict:
    """The admin approves (the change applies now) or rejects a pending request."""
    r = conn.execute(
        select(account_requests).where(account_requests.c.id == request_id).with_for_update()
    ).one_or_none()
    if r is None or r.status != "pending":
        raise RequestRefused("That request isn't waiting for a decision.", 404)
    if approve:
        _apply(conn, r)
    r = conn.execute(
        update(account_requests)
        .where(account_requests.c.id == request_id)
        .values(
            status="approved" if approve else "rejected",
            decided_at=func.now(),
            decided_by="admin",
            note=(note or "").strip() or None,
        )
        .returning(account_requests)
    ).one()
    username = conn.execute(select(accounts.c.username).where(accounts.c.id == r.account_id)).scalar_one()
    change = f"username to {r.new_username}" if r.kind == "username" else "password"
    events.log(
        conn,
        "system",
        f"account.{'approved' if approve else 'rejected'}",
        f"The admin {'approved' if approve else 'rejected'} {username}'s request to change their {change}.",
        subject_type="account_request",
        subject_id=r.id,
    )
    return _request_out(r, username)


def settings_of(conn: Connection, account_id: str, is_admin: bool) -> dict:
    """What Settings shows: your username, how many changes you have left, your recent requests."""
    now = conn.execute(select(func.now())).scalar_one()
    username = conn.execute(select(accounts.c.username).where(accounts.c.id == account_id)).scalar_one()
    mine = conn.execute(
        select(account_requests)
        .where(account_requests.c.account_id == account_id)
        .order_by(account_requests.c.id.desc())
        .limit(10)
    ).all()
    out = {
        "username": username,
        "limits": [_usage(conn, account_id, k, now) for k in LIMITS],
        "requests": [_request_out(r, username) for r in mine],
        "needs_approval": not is_admin,
    }
    if is_admin:
        out["pending_for_admin"] = conn.execute(
            select(func.count()).select_from(account_requests).where(account_requests.c.status == "pending")
        ).scalar_one()
    return out


def pending_requests(conn: Connection) -> list[dict]:
    """The admin's queue, oldest first."""
    rows = conn.execute(
        select(account_requests, accounts.c.username)
        .join(accounts, accounts.c.id == account_requests.c.account_id)
        .where(account_requests.c.status == "pending")
        .order_by(account_requests.c.id)
    ).all()
    return [_request_out(r, r.username) for r in rows]


if __name__ == "__main__":
    from app.db import get_engine

    parser = argparse.ArgumentParser()
    parser.add_argument("--reload", action="store_true", help="reset every password to seed/accounts.json")
    args = parser.parse_args()
    with get_engine().begin() as conn:
        n = reload_passwords(conn) if args.reload else ensure_accounts(conn)
    print("Accounts ready", f"({n} added)")
