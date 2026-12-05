"""Give every fictional employee (and the admin) a username and a new random password.

    cd backend && uv run python scripts/make_demo_accounts.py

Writes the hashes to seed/accounts.json (committed: only hashes) and the passwords in plain
text to demo-accounts.local.md at the repository root (git-ignored: keep it to yourself).
Databases load accounts.json only for accounts they don't have yet, so after re-running this,
reset passwords in an existing database with `uv run python -m app.accounts --reload`.
"""

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from app.passwords import hash_password, new_password  # noqa: E402

ADMINS = [{"id": "admin", "name": "Admin", "username": "admin"}]


def main() -> None:
    people = json.loads((REPO / "seed" / "people.json").read_text())
    teams = {t["key"]: t["name"] for t in people["teams"]}
    rows, accounts = [], []
    for a in ADMINS:
        pw = new_password()
        accounts.append(
            {"id": a["id"], "username": a["username"], "admin": True, "passwordHash": hash_password(pw)}
        )
        rows.append((a["name"], "Admin: can act as anyone", a["username"], pw))
    for p in people["people"]:
        pw = new_password()
        username = p["id"]
        accounts.append(
            {"id": p["id"], "username": username, "admin": False, "passwordHash": hash_password(pw)}
        )
        rows.append((p["name"], f"{teams[p['team']]} · {p['role']}", username, pw))

    (REPO / "seed" / "accounts.json").write_text(
        json.dumps(
            {
                "_about": "Demo sign-in accounts: scrypt hashes only. The passwords are in demo-accounts.local.md "
                "(git-ignored) on the machine that ran backend/scripts/make_demo_accounts.py.",
                "accounts": accounts,
            },
            indent=2,
        )
        + "\n"
    )
    lines = [
        "# Ticket Radar demo accounts",
        "",
        "Fictional accounts for testing sign-in. Keep this file private: it is git-ignored.",
        "Sign in at the site's **Sign in** button with a username and password below.",
        "",
        "| Person | Team · role | Username | Password |",
        "| --- | --- | --- | --- |",
        *[f"| {n} | {t} | `{u}` | `{pw}` |" for n, t, u, pw in rows],
        "",
    ]
    (REPO / "demo-accounts.local.md").write_text("\n".join(lines))
    print(f"{len(accounts)} accounts: hashes in seed/accounts.json, passwords in demo-accounts.local.md")


if __name__ == "__main__":
    main()
