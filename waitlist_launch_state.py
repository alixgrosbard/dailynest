"""Who has already been sent the waitlist launch email.

The job of this memory is one thing: never email the same person twice. It
used to be one JSON file (`waitlist_launch_sent.json`) beside the database
on the Render disk, which pins the web service to that disk
(docs/postgres/DISK_FILES_INVENTORY.md). It is now one `app_state` row per
address, `waitlist_launch_sent:<lowercased email>`.

A send is CLAIMED before the email goes out (`claim_send`), atomically, so two
runs of the route at the same instant cannot both mail the same person. The
routes give the claim back (`release_send`) if the send fails, so a failed
send stays retryable exactly as it was when the file was only written after a
successful send. The one new way to lose a send is a process killed between
the claim and the send; that leaves the address marked sent and unmailed, and
`force_resend=1` on the route is the way to send it (the old failure, a kill
between the send and the file write, was a second email, which is the worse
one for this job).

The old file is read once, by `ensure_migrated`, and its addresses are carried
into the table. Every read that cannot reach the database raises: callers must
refuse to send when they cannot tell whether someone was already mailed.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

import app_state

KEY_PREFIX = 'waitlist_launch_sent:'
MIGRATED_KEY = 'migrated:waitlist_launch_sent'
# What a claim stores. A constant on purpose: `app_state.claim` is true only
# when the stored value differs, so a per-send timestamp would let a second
# concurrent run "win" against the first. The row's own updated_at is the
# time of the send. Rows carried in from the old file keep their timestamp.
CLAIMED = '1'


def legacy_path() -> Path:
    """The old JSON file. Read once, only to carry it into the table."""
    db_path = os.environ.get(
        'DATABASE_PATH', str(Path(__file__).parent / 'data' / 'dailynest.db'))
    return Path(db_path).parent / 'waitlist_launch_sent.json'


def key_for(email: str) -> str:
    return KEY_PREFIX + (email or '').strip().lower()


def ensure_migrated() -> None:
    """Carry every address in the old file into the table, once.

    Raises if the database cannot be reached. A missing file is simply
    nothing to carry. An unreadable file is logged and treated as empty, as
    the old code did, but the once-only marker is NOT set, so it is read
    again next time (someone may have fixed the file).
    """
    if app_state.get(MIGRATED_KEY) is not None:
        return
    path = legacy_path()
    sent = {}
    readable = True
    try:
        if path.exists():
            got = json.loads(path.read_text())
            sent = got if isinstance(got, dict) else {}
    except Exception as e:
        readable = False
        print(f'[WaitlistLaunch] State file unreadable, starting fresh: {e}')
    for email, sent_at in sent.items():
        key = key_for(email)
        if app_state.get(key) is None:
            app_state.set(key, str(sent_at or CLAIMED))
    if readable:
        app_state.set(MIGRATED_KEY, '1')


def already_sent(email: str) -> Optional[str]:
    """When they were mailed (or a bare marker), or None if they were not."""
    ensure_migrated()
    return app_state.get(key_for(email))


def claim_send(email: str, force: bool = False) -> Tuple[bool, Optional[str]]:
    """Take this address's send. Returns (won, previous_value).

    Without `force`, won is True for exactly one caller ever. With `force`
    the caller re-sends on purpose and the row is overwritten; `previous`
    lets `release_send` put it back if that send fails.
    """
    ensure_migrated()
    key = key_for(email)
    previous = app_state.get(key)
    if force:
        stamp = datetime.utcnow().isoformat() + 'Z'
        app_state.set(key, stamp)
        return True, previous
    if previous is not None:
        return False, previous
    return bool(app_state.claim(key, CLAIMED)), None


def release_send(email: str, previous: Optional[str]) -> None:
    """Give a claim back after a failed send: restore what was there, or
    remove the row. Never raises (a failed release only means the address
    stays marked, which is the safe side for this job)."""
    try:
        key = key_for(email)
        if previous is None:
            app_state.delete(key)
        else:
            app_state.set(key, previous)
    except Exception as e:
        print(f'[WaitlistLaunch] could not release the claim for {email}: {e}')
