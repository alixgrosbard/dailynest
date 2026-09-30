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

from typing import Optional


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
