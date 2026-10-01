"""Which database engine this process talks to (Postgres cutover item 3).

`DATABASE_BACKEND` unset, empty or `sqlite` = SQLite, exactly as it has always
been. `postgres` = the Postgres backend (`database_pg.PostgresDatabase`, DSN
from `DATABASE_URL`). Anything else raises: a typo must stop the process at
the first `Database()`, never quietly pick an engine for a family's data.

Read at call time (never at import), so a test or a restart-free flag check
sees the current environment. No imports from the rest of the app: this
module sits underneath `database.py`.

Rollback = unset the variable and restart. See docs/postgres/CUTOVER_PLAN.md.
SUNSET: retires after the cutover has run clean for a couple of weeks and
SQLite is deleted; until then it is the one place that answers "which engine".
"""

import os

ENV_VAR = 'DATABASE_BACKEND'
SQLITE = 'sqlite'
POSTGRES = 'postgres'
_VALID = (SQLITE, POSTGRES)


def backend() -> str:
    """Return 'sqlite' or 'postgres'. Raises ValueError on anything else."""
    raw = os.environ.get(ENV_VAR)
    if raw is None or not raw.strip():
        return SQLITE
    value = raw.strip().lower()
    if value not in _VALID:
        raise ValueError(
            f"{ENV_VAR}={raw!r} is not a database backend; "
            f"use one of {', '.join(repr(v) for v in _VALID)} (or leave it unset)"
        )
    return value


def is_postgres() -> bool:
    return backend() == POSTGRES
