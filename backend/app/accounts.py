"""Sign-in accounts: one per fictional employee, plus the admin.

Passwords are stored only as scrypt hashes (app/passwords.py). seed/accounts.json holds the
hashes the demo starts with; a database loads each account once, so a changed password
survives later releases and demo resets. Five wrong passwords lock an account for
15 minutes, which keeps guessing slow without any extra service.

    uv run python -m app.accounts --reload   # put every password back to seed/accounts.json
"""

import argparse
import json
from datetime import timedelta

from sqlalchemy import Connection, func, insert, select, update

from app import events
from app.config import SEED_DIR
from app.passwords import check_password, hash_password
from app.tables import accounts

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


def change_password(conn: Connection, account_id: str, current: str, new: str) -> None:
    row = conn.execute(select(accounts).where(accounts.c.id == account_id).with_for_update()).one()
    if not check_password(current, row.password_hash):
        raise SignInFailed("The current password is wrong.")
    if len(new) < MIN_LENGTH:
        raise ValueError(f"Use at least {MIN_LENGTH} characters.")
    if new == current:
        raise ValueError("Pick a password you haven't used here.")
    conn.execute(
        update(accounts)
        .where(accounts.c.id == account_id)
        .values(password_hash=hash_password(new), password_changed_at=func.now())
    )


if __name__ == "__main__":
    from app.db import get_engine

    parser = argparse.ArgumentParser()
    parser.add_argument("--reload", action="store_true", help="reset every password to seed/accounts.json")
    args = parser.parse_args()
    with get_engine().begin() as conn:
        n = reload_passwords(conn) if args.reload else ensure_accounts(conn)
    print("Accounts ready", f"({n} added)")
