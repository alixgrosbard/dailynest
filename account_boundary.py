"""Stop one account's item from riding another account's letter.

A letter or dashboard may only contain rows that belong to the account
it is being built for. A row that names a different account is removed,
logged, and the build is refused. A later public calendar registry is
not involved here: this only checks ownership of items already in hand.
"""

from typing import Callable, Iterable, List, Optional


class ForeignAccountItem(RuntimeError):
    """The build included an item from a different account."""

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


def item_owner(item) -> Optional[str]:
    """The account a row says it belongs to, if it says."""
    if not isinstance(item, dict):
        return None
    for key in _OWNER_KEYS:
        raw = item.get(key)
        if raw is None:
            continue
        text = str(raw).strip()
        if text:
            return text
    return None


def screen_items(recipient_user_id, items: Iterable, *, surface: str = 'letter',
                 alert: Optional[Callable] = None) -> List:
    """Keep rows for this account. Refuse the build if any row is not.

    A row with no owner was assembled inside this account's build, so it
    stays. It is not tagged: a tag would stick to a row the next letter
    reuses and look like another account. A row that names someone else
    is dropped, the alert fires, and ForeignAccountItem is raised so the
    letter is not sent.
    """
    recipient = str(recipient_user_id or '').strip()
    kept = []
    blocked = 0
    for item in list(items or []):
        owner = item_owner(item)
        if owner and recipient and owner != recipient:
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


def screen_parsed(recipient_user_id, parsed, *, surface: str = 'letter',
                  alert: Optional[Callable] = None):
    """Screen every letter bin on a parsed briefing. Raises on a mismatch."""
    if not isinstance(parsed, dict):
        return parsed
    recipient = str(recipient_user_id or '').strip()
    if not recipient:
        return parsed
    out = dict(parsed)
    for key in ITEM_BINS:
        rows = out.get(key)
        if isinstance(rows, list) and rows and all(
                isinstance(row, dict) for row in rows):
            out[key] = screen_items(
                recipient, rows, surface=surface, alert=alert)
    return out
