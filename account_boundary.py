"""Stop one account's item from riding another account's letter.

A letter or dashboard may only contain rows that belong to the account
it is being built for. Every row has to name that account, and every
owner field on the row has to agree. A row with no owner, a row that
names someone else, or a row that names two accounts is logged and the
build is refused.

The check never fills in a missing owner. The account is recorded
earlier, when the row is built from that account's own mail, upload,
or calendar fetch.
"""

from typing import Callable, Iterable, List, Optional


class ForeignAccountItem(RuntimeError):
    """The build included an item that is not this account's."""

    def __init__(self, recipient_user_id, surface, count):
        self.recipient_user_id = str(recipient_user_id or '')
        self.surface = surface or ''
        self.count = int(count or 0)
        super().__init__(
            'blocked %s item(s) from another account on %s'
            % (self.count, self.surface or 'letter'))


_OWNER_KEYS = ('account_id', 'user_id', 'owner_id')

# Bins that carry letter or dashboard rows. Other lists (kid rosters,
# email blobs) are left alone.
ITEM_BINS = (
    'events', 'action_items', 'items_to_bring', 'schedule_changes',
    'coming_up', 'must_know', 'worth_knowing', 'today', 'this_week',
    'looking_ahead', 'todos', 'items', 'rows',
)


def item_owners(item) -> Optional[List[str]]:
    """Every account a row names. None when the row is not a dict."""
    if not isinstance(item, dict):
        return None
    found = []
    for key in _OWNER_KEYS:
        raw = item.get(key)
        if raw is None:
            continue
        text = str(raw).strip()
        if text and text not in found:
            found.append(text)
    return found


def item_owner(item) -> Optional[str]:
    """The account a row says it belongs to, when it names exactly one."""
    owners = item_owners(item)
    if not owners or len(owners) != 1:
        return None
    return owners[0]


def screen_items(recipient_user_id, items: Iterable, *, surface: str = 'letter',
                 alert: Optional[Callable] = None) -> List:
    """Keep rows for this account. Refuse the build if any row is not.

    A row must name this account, and every owner field it carries must
    be that same account. A missing owner, a foreign owner, two different
    owners, or a value that is not a row is logged and ForeignAccountItem
    is raised so the letter is not sent and the dashboard does not show it.
    """
    recipient = str(recipient_user_id or '').strip()
    kept = []
    blocked = 0
    for item in list(items or []):
        owners = item_owners(item)
        if (not recipient or not owners
                or any(owner != recipient for owner in owners)):
            blocked += 1
            continue
        kept.append(item)
    if blocked:
        print('[account-boundary] blocked %s item(s) surface=%s recipient=%s'
              % (blocked, surface, recipient))
        if alert is not None:
            try:
                alert(recipient, surface, blocked)
            except Exception as exc:  # noqa: BLE001 — the refusal still stands
                print('[account-boundary] alert failed: %s' % exc)
        raise ForeignAccountItem(recipient, surface, blocked)
    return kept


def note_source_owner(row, source_user_id):
    """Record the account that produced this row, when the row names nobody.

    A row that already names an account is left exactly as it is, so a
    leaked row cannot be reassigned by filling in the recipient.
    """
    if not isinstance(row, dict):
        return row
    source = str(source_user_id or '').strip()
    if not source or item_owners(row):
        return row
    for key in _OWNER_KEYS:
        row[key] = source
    return row


# How many rows were left off a letter because they claimed another mailbox.
# The log line carries the count and the account handle, never the row text.
DROPPED_FOREIGN_MAILBOX = 0

# The only build error the letter-facts check treats as a pass: the letter
# did not send because a row claimed another account. Must stay this string.
ACCOUNT_ISOLATION_REFUSAL = 'account_isolation'


def _unverified_foreign_claim(row, recipient) -> bool:
    """True when a row has no verified mailbox but claims another account's."""
    if not isinstance(row, dict):
        return False
    recipient = str(recipient or '').strip()
    if not recipient:
        return False
    verified = str(row.get('source_mailbox_user_id') or '').strip()
    claim = str(row.get('_source_mailbox_user_id_claim') or '').strip()
    return bool(not verified and claim and claim != recipient)


def carry_source_owner(source_user_id, parsed):
    """Record one account on the rows of a briefing built from its own sources.

    Called by the letter pipeline after that account's mail and store
    have been turned into rows. Rows that already name someone are not
    touched. A row that claims another account's mailbox is left off,
    and that drop is counted. This function still returns the remaining
    rows. The send path reads the drop and refuses the letter.
    """
    global DROPPED_FOREIGN_MAILBOX
    if not isinstance(parsed, dict):
        return parsed
    dropped = 0
    for key in ITEM_BINS:
        rows = parsed.get(key)
        if not isinstance(rows, list):
            continue
        kept = []
        for row in rows:
            if _unverified_foreign_claim(row, source_user_id):
                dropped += 1
                continue
            note_source_owner(row, source_user_id)
            kept.append(row)
        if len(kept) != len(rows):
            rows[:] = kept
    if dropped:
        DROPPED_FOREIGN_MAILBOX += dropped
        parsed['_foreign_mailbox_dropped'] = int(
            parsed.get('_foreign_mailbox_dropped') or 0) + dropped
        print('[account-boundary] dropped %s row(s) recipient=%s'
              % (dropped, str(source_user_id or '').strip()))
    return parsed


def refusal_for_foreign_mailbox(parsed):
    """The structured refusal when a row claimed another account's mailbox.

    Dropping that row and still sending the rest is not enough. The
    letter does not go out. The result has the error code and no rows.
    """
    if not isinstance(parsed, dict):
        return None
    try:
        dropped = int(parsed.get('_foreign_mailbox_dropped') or 0)
    except (TypeError, ValueError):
        return None
    if dropped <= 0:
        return None
    return {
        'error': 'blocked %s item(s) from another account on letter' % dropped,
        'error_code': ACCOUNT_ISOLATION_REFUSAL,
    }


def ownership_proof(recipient_user_id, parsed) -> dict:
    """Evidence that every row already passed the screen for this account.

    Written onto a parked letter after the check, and read again when
    that letter is released. A missing proof, a different account, or a
    row count with no owner does not pass.
    """
    recipient = str(recipient_user_id or '').strip()
    owners = []
    count = 0
    if isinstance(parsed, dict):
        for key in ITEM_BINS:
            rows = parsed.get(key)
            if not isinstance(rows, list):
                continue
            for row in rows:
                found = item_owners(row)
                if found is None:
                    continue
                count += 1
                for owner in found:
                    if owner not in owners:
                        owners.append(owner)
    return {'recipient': recipient, 'rows': count, 'owners': owners}


def proof_allows_release(recipient_user_id, proof) -> bool:
    """True only for proof this account produced for its own rows."""
    if not isinstance(proof, dict):
        return False
    recipient = str(recipient_user_id or '').strip()
    if not recipient or str(proof.get('recipient') or '').strip() != recipient:
        return False
    owners = proof.get('owners')
    if not isinstance(owners, list):
        return False
    try:
        rows = int(proof.get('rows') or 0)
    except (TypeError, ValueError):
        return False
    if rows < 0 or (rows and not owners):
        return False
    return all(str(owner or '').strip() == recipient for owner in owners)


def screen_parsed(recipient_user_id, parsed, *, surface: str = 'letter',
                  alert: Optional[Callable] = None):
    """Screen every letter bin on a parsed briefing. Raises on a mismatch.

    A bin that mixes rows and other values is refused. The other values
    used to make the whole bin skip the check.
    """
    if not isinstance(parsed, dict):
        return parsed
    recipient = str(recipient_user_id or '').strip()
    # A render that names no account is not a letter to anyone. The send
    # path always has an account; the checker still refuses a row that
    # names nobody once that account is known.
    if not recipient:
        return parsed
    out = dict(parsed)
    for key in ITEM_BINS:
        rows = out.get(key)
        if not isinstance(rows, list) or not rows:
            continue
        dicts = [row for row in rows if isinstance(row, dict)]
        if not dicts:
            continue
        if len(dicts) != len(rows):
            print('[account-boundary] blocked mixed bin surface=%s recipient=%s key=%s'
                  % (surface, recipient, key))
            if alert is not None:
                try:
                    alert(recipient, surface, len(rows))
                except Exception as exc:  # noqa: BLE001
                    print('[account-boundary] alert failed: %s' % exc)
            raise ForeignAccountItem(recipient, surface, len(rows))
        out[key] = screen_items(
            recipient, rows, surface=surface, alert=alert)
    return out
