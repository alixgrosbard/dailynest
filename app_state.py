"""Small key/value memory kept in the database, not in files on the disk.

Run-now tokens ("the same token never fires twice") and once-a-day claims
used to be dot-files beside dailynest.db on the Render disk. A file on that
disk pins the web service to it, so every deploy stops the old box before
starting the new one (docs/postgres/DISK_FILES_INVENTORY.md). One
`app_state` table (key, text value, updated_at) holds all of them instead.

Each call opens the live store (`Database()`) and lets any error propagate:
the callers own their fail-safe behavior (a token that cannot be remembered
must refuse, a day claim that cannot be remembered still runs) and would
otherwise have it hidden from them.

`migrate_legacy_file` carries a value remembered on disk before this
shipped into the table, so a run-now token Alix already spent does not fire
a second time the first time the new code reads it.
"""

import json
from typing import Any, Optional


def _db():
    from database import Database
    return Database()


def get(key: str) -> Optional[str]:
    """The stored value, or None when nothing is stored."""
    return _db().get_app_state(key)


def set(key: str, value: str) -> None:  # noqa: A001 - module API name
    """Store `value` under `key` (upsert)."""
    _db().set_app_state(key, value)


def claim(key: str, value: str) -> bool:
    """Atomically store `value`. True only if it was absent or different.

    False means it was already exactly that, so the caller lost the race or
    is repeating itself. One statement in the database, so two sweeps (the
    in-process scheduler and a cron) asking at the same instant cannot both
    get True.
    """
    return bool(_db().claim_app_state(key, value))


def delete(key: str) -> None:
    _db().delete_app_state(key)


def prune(prefix: str, older_than_days: float) -> int:
    """Delete rows whose key starts with `prefix` and that were last written
    more than `older_than_days` ago. Returns how many went. The prefix is
    matched literally, and an empty one is refused."""
    return int(_db().prune_app_state(prefix, older_than_days) or 0)


def acquire_lease(key: str, owner: str, ttl_seconds: float) -> bool:
    """Take a lock kept in the database. True only if this call holds it.

    The row is taken when absent, when `owner` already holds it (asking
    again refreshes it), or when the holder stopped renewing for longer
    than `ttl_seconds` (it died). Replaces an `fcntl` file lock, which only
    works for processes sharing one disk. One statement in the database, so
    two callers asking at once cannot both get True.
    """
    return bool(_db().acquire_app_state_lease(key, owner, ttl_seconds))


def release_lease(key: str, owner: str) -> None:
    """Give a lease back. A no-op unless `owner` still holds it."""
    _db().release_app_state_lease(key, owner)


def get_json(key: str, default: Any = None) -> Any:
    """The stored value parsed as JSON, or `default` when nothing is stored
    or what is stored is not JSON. A database that cannot be reached still
    raises, like `get`."""
    raw = get(key)
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def set_json(key: str, obj: Any) -> None:
    """Store `obj` as JSON (keys sorted, so equal objects store equal text)."""
    set(key, json.dumps(obj, sort_keys=True))


def migrate_legacy_file(key: str, path: str) -> None:
    """If `key` has no value yet and the old dot-file at `path` has one,
    copy the file's stripped contents in. Swallows every error: a missing,
    unreadable or empty file, or a database that cannot be reached, just
    means there is nothing to carry over."""
    try:
        if get(key) is not None:
            return
        with open(path, encoding='utf-8') as f:
            value = f.read().strip()
        if value:
            set(key, value)
    except Exception:
        pass


def migrate_legacy_json_file(key: str, path: str) -> None:
    """Like `migrate_legacy_file`, for a JSON file: if `key` has no value yet
    and the file at `path` parses as JSON, store it. A file that is missing,
    unreadable or not JSON, and a database that cannot be reached, all just
    mean there is nothing to carry over."""
    try:
        if get(key) is not None:
            return
        with open(path, encoding='utf-8') as f:
            obj = json.load(f)
        set_json(key, obj)
    except Exception:
        pass
